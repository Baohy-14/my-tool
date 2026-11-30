import os
import re
import json
import time
import math
import shutil
import base64
import asyncio
import subprocess
import requests
import gradio as gr
from bs4 import BeautifulSoup
import edge_tts
from gtts import gTTS
from PIL import Image, ImageDraw, ImageFont

try:
    import yt_dlp
    HAS_YTDLP = True
except Exception:
    HAS_YTDLP = False

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
OUTPUT_DIR = os.path.join(BASE_DIR, "VIDEO_THREADS_HOAN_CHINH")
TEMP_DIR = os.path.join(BASE_DIR, "temp_threads_v115_pinned")
CARDS_DIR = os.path.join(TEMP_DIR, "hd_cards")

os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(TEMP_DIR, exist_ok=True)
os.makedirs(CARDS_DIR, exist_ok=True)

EXTRACTED_META = {}
ITEM_CUSTOM_MEMES = {}
EXTRACTED_POST_VIDEO_PATH = None

def get_item_key(username, text):
    u = re.sub(r'\s+', '', str(username).lower().lstrip("@"))
    t = re.sub(r'\s+', ' ', str(text).strip().lower())[:50]
    return f"{u}||{t}"

def find_ffmpeg():
    if shutil.which("ffmpeg"):
        return "ffmpeg"
    local_appdata = os.environ.get("LOCALAPPDATA", "")
    winget_dir = os.path.join(local_appdata, "Microsoft", "WinGet", "Packages")
    if os.path.exists(winget_dir):
        for root, _, files in os.walk(winget_dir):
            if "ffmpeg.exe" in files:
                return os.path.join(root, "ffmpeg.exe")
    return "ffmpeg"

FFMPEG_EXE = find_ffmpeg()

def get_vn_font(size=30, bold=True):
    win_fonts = [
        "C:/Windows/Fonts/segoeuib.ttf" if bold else "C:/Windows/Fonts/segoeui.ttf",
        "C:/Windows/Fonts/arialbd.ttf" if bold else "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/tahomabd.ttf" if bold else "C:/Windows/Fonts/tahoma.ttf",
    ]
    for fp in win_fonts:
        if os.path.exists(fp):
            try:
                return ImageFont.truetype(fp, size=size)
            except Exception:
                pass
    return ImageFont.load_default()

def get_exact_audio_duration(file_path):
    if not os.path.exists(file_path):
        return 0.0
    cmd = [FFMPEG_EXE, "-i", file_path]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="ignore")
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", proc.stderr)
    if m:
        return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    return 0.0

def has_audio_stream(file_path):
    if not os.path.exists(file_path):
        return False
    cmd = [FFMPEG_EXE, "-i", file_path]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="ignore")
    return "Audio:" in proc.stderr

# ==============================================================================
# 0. BỘ NHẬN DIỆN LINK BÀI VIẾT CHÍNH & CHẶN BÌNH LUẬN GẮN LINK GIỎ HÀNG
# ==============================================================================

SHOPPING_SPAM_URL_REGEX = re.compile(
    r'(?:https?://|www\.|[a-zA-Z0-9-]+\.(?:vn|com|net|me|io|ly|ee|shop|store|xyz)/|'
    r's\.shopee|shp\.ee|shopee\.vn|vt\.tiktok|vm\.tiktok|tiktok\.com/@|lazada\.vn|lzd\.co|'
    r'tiki\.vn|bit\.ly|tinyurl\.com|linktr\.ee|beacons\.ai|instabio|kol\.com)',
    re.IGNORECASE
)

SHOPPING_SPAM_PHRASES = [
    "giỏ hàng", "link mua", "link sản phẩm", "link sp", "link ở bio", "link dưới cmt",
    "link dưới bình luận", "mua ở đây", "mua tại đây", "chỗ mua", "link áo", "link quần",
    "link giày", "link váy", "link đồ", "check bio", "vào trang cá nhân", "ghim ở bio",
    "click vào link", "bấm vào link", "nhấp vào link", "mã giảm giá", "voucher giảm",
    "săn sale", "tiếp thị liên kết", "affiliate", "order tại", "inbox để mua"
]

def is_shopping_or_link_spam_comment(text):
    if not text or not str(text).strip():
        return False
    clean_t = str(text).strip()
    low_t = clean_t.lower()
    if SHOPPING_SPAM_URL_REGEX.search(clean_t):
        return True
    for phrase in SHOPPING_SPAM_PHRASES:
        if phrase in low_t:
            return True
    return False

def parse_threads_url_info(url):
    """
    Trích xuất cả Tên tác giả (@username) và Mã bài viết (Shortcode) từ đường link Threads:
    VD: https://www.threads.net/@ngoc_huy201/post/C_abc123xyz -> ('ngoc_huy201', 'C_abc123xyz')
    """
    if not url:
        return None, None
    s = str(url).strip()
    m_user = re.search(r'/@([A-Za-z0-9._-]+)', s)
    m_code = re.search(r'/(?:post|t)/([A-Za-z0-9_-]+)', s)
    author = m_user.group(1) if m_user else None
    shortcode = m_code.group(1) if m_code else None
    return author, shortcode

# ==============================================================================
# 1. TẠO GIỌNG ĐỌC SIÊU TỐC SONG SONG (PARALLEL ASYNC TTS)
# ==============================================================================

async def generate_comment_voice_synced(text, output_mp3, voice_name="vi-VN-HoaiMyNeural", sem=None):
    async def _worker():
        clean_txt = re.sub(r'[*_#~`>|\\/<>{}\[\]]+', ' ', str(text))
        clean_txt = re.sub(r'\s+', ' ', clean_txt).strip() or "Bình luận."
        raw_tmp = output_mp3 + "_raw.mp3"
        if os.path.exists(raw_tmp):
            try:
                os.remove(raw_tmp)
            except Exception:
                pass

        ok = False
        for attempt in range(3):
            try:
                comm = edge_tts.Communicate(clean_txt[:1800], voice_name)
                await comm.save(raw_tmp)
                if os.path.exists(raw_tmp) and os.path.getsize(raw_tmp) > 600:
                    ok = True
                    break
            except Exception:
                await asyncio.sleep(0.25 * (attempt + 1))

        if not ok:
            try:
                tts = gTTS(text=clean_txt[:1800], lang="vi")
                tts.save(raw_tmp)
                if os.path.exists(raw_tmp) and os.path.getsize(raw_tmp) > 400:
                    ok = True
            except Exception:
                ok = False

        if ok and os.path.exists(raw_tmp):
            subprocess.run([
                FFMPEG_EXE, "-y", "-i", raw_tmp,
                "-af", "silenceremove=start_periods=1:start_silence=0.03:start_threshold=-46dB,apad=pad_dur=0.06",
                "-vn", "-ar", "44100", "-ac", "2", "-b:a", "192k", "-f", "mp3", output_mp3
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                os.remove(raw_tmp)
            except Exception:
                pass
        else:
            subprocess.run([
                FFMPEG_EXE, "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
                "-t", "1.5", "-b:a", "192k", output_mp3
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return output_mp3

    if sem is not None:
        async with sem:
            return await _worker()
    return await _worker()

# ==============================================================================
# 2. DỰNG HTML & CHỤP HÀNG LOẠT THẺ BÌNH LUẬN TRONG 1 PHIÊN DUY NHẤT (TURBO BATCH)
# ==============================================================================

IMAGE_URI_CACHE = {}

def image_file_to_data_uri(path_or_url):
    if not path_or_url:
        return ""
    key = str(path_or_url).strip()
    if key in IMAGE_URI_CACHE:
        return IMAGE_URI_CACHE[key]
    if key.startswith("data:image"):
        return key
    try:
        if os.path.exists(key):
            with open(key, "rb") as f:
                b64 = base64.b64encode(f.read()).decode("utf-8")
            uri = f"data:image/jpeg;base64,{b64}"
            IMAGE_URI_CACHE[key] = uri
            return uri
        elif key.startswith("http"):
            r = requests.get(key, headers={"User-Agent": "Mozilla/5.0"}, timeout=8)
            if r.status_code == 200 and len(r.content) > 300:
                b64 = base64.b64encode(r.content).decode("utf-8")
                uri = f"data:image/jpeg;base64,{b64}"
                IMAGE_URI_CACHE[key] = uri
                return uri
    except Exception:
        pass
    return ""

def build_threads_card_html(
    username,
    content_text,
    time_str="5 ngày",
    likes_str="52",
    replies_str="",
    reposts_str="",
    shares_str="1",
    avatar_src="",
    media_src="",
    author_avatar_src="",
    fanpage_name="",
    fanpage_logo_src="",
    embed_watermark_in_card=True
):
    av_uri = image_file_to_data_uri(avatar_src)
    media_uri = image_file_to_data_uri(media_src)
    author_av_uri = image_file_to_data_uri(author_avatar_src) or av_uri
    fp_logo_uri = image_file_to_data_uri(fanpage_logo_src)

    clean_user = str(username).strip().lstrip("@") or "threads_user"
    first_letter = clean_user[0].upper()
    clean_fp = str(fanpage_name).strip()

    avatar_html = (
        f'<img src="{av_uri}" class="avatar-img" />'
        if av_uri else
        f'<div class="avatar-fallback">{first_letter}</div>'
    )

    author_like_html = (
        f'''
        <div class="author-liked">
            <img src="{author_av_uri}" class="mini-author-av" />
            <div class="mini-heart">❤️</div>
        </div>
        ''' if author_av_uri else ''
    )

    media_watermark_html = (
        f'<div class="meme-watermark">{clean_fp}</div>'
        if (clean_fp and embed_watermark_in_card) else ''
    )

    media_html = (
        f'''
        <div class="media-container">
            <img src="{media_uri}" class="media-img" />
            {media_watermark_html}
        </div>
        ''' if media_uri else ''
    )

    fp_logo_tag = f'<img src="{fp_logo_uri}" class="fp-mini-logo" />' if fp_logo_uri else '<span>🛡️</span>'
    card_owner_badge_html = (
        f'''
        <div class="fp-card-badge">
            {fp_logo_tag}
            <span>{clean_fp}</span>
        </div>
        ''' if (clean_fp and embed_watermark_in_card) else ''
    )

    return f"""
    <!DOCTYPE html>
    <html>
    <head>
    <meta charset="utf-8">
    <style>
        * {{ box-sizing: border-box; margin: 0; padding: 0; -webkit-font-smoothing: antialiased; }}
        body {{
            background: transparent;
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
            padding: 10px;
            display: inline-block;
        }}
        .threads-card {{
            width: 620px;
            background: #ffffff;
            border-radius: 28px;
            padding: 22px 24px 20px 22px;
            box-shadow: 0 10px 28px rgba(0, 0, 0, 0.16);
            border: 1px solid rgba(0, 0, 0, 0.06);
            display: flex;
            flex-direction: row;
            gap: 15px;
            position: relative;
        }}
        .left-col {{ display: flex; flex-direction: column; align-items: center; width: 54px; flex-shrink: 0; }}
        .avatar-wrapper {{ position: relative; width: 52px; height: 52px; }}
        .avatar-img, .avatar-fallback {{
            width: 52px; height: 52px; border-radius: 50%; object-fit: cover; border: 1px solid rgba(0,0,0,0.08);
        }}
        .avatar-fallback {{
            background: linear-gradient(135deg, #6366f1, #ec4899);
            color: #fff; font-weight: 700; font-size: 23px; display: flex; align-items: center; justify-content: center;
        }}
        .plus-badge {{
            position: absolute; bottom: -2px; right: -2px; width: 21px; height: 21px;
            background: #000000; color: #ffffff; border-radius: 50%; border: 2.2px solid #ffffff;
            display: flex; align-items: center; justify-content: center; font-size: 15px; font-weight: 700; line-height: 1;
        }}
        .right-col {{ flex: 1; min-width: 0; }}
        .header-row {{ display: flex; align-items: center; justify-content: space-between; margin-bottom: 4px; }}
        .user-info {{ display: flex; align-items: baseline; gap: 8px; }}
        .username {{ font-size: 19px; font-weight: 700; color: #000000; letter-spacing: -0.2px; }}
        .timestamp {{ font-size: 18px; font-weight: 400; color: #999999; }}
        .top-right-badges {{ display: flex; align-items: center; gap: 12px; }}
        .author-liked {{ position: relative; width: 26px; height: 26px; }}
        .mini-author-av {{ width: 24px; height: 24px; border-radius: 50%; object-fit: cover; }}
        .mini-heart {{ position: absolute; bottom: -3px; left: -6px; font-size: 12px; }}
        .threads-logo {{ width: 24px; height: 24px; color: #000000; }}
        .content-text {{
            font-size: 20px; line-height: 1.42; color: #0f0f0f; font-weight: 400;
            word-wrap: break-word; white-space: pre-wrap; margin-bottom: 12px;
        }}
        .media-container {{
            margin-top: 6px; margin-bottom: 14px; border-radius: 16px; overflow: hidden;
            border: 1px solid rgba(0, 0, 0, 0.08); background: #ffffff; max-height: 440px;
            display: flex; justify-content: center; align-items: center; position: relative;
        }}
        .media-img {{ width: 100%; max-height: 440px; object-fit: contain; display: block; }}
        .meme-watermark {{
            position: absolute; top: 22%; right: 16px; font-size: 22px; font-weight: 800; color: #ffffff;
            text-shadow: -2px -2px 0 #7a7a7a, 2px -2px 0 #7a7a7a, -2px 2px 0 #7a7a7a, 2px 2px 0 #7a7a7a, 0 3px 6px rgba(0,0,0,0.35);
            opacity: 0.92; letter-spacing: 0.5px; pointer-events: none;
        }}
        .footer-bar {{ display: flex; align-items: center; justify-content: space-between; margin-top: 6px; }}
        .actions-row {{ display: flex; align-items: center; gap: 24px; color: #1c1c1e; }}
        .action-item {{ display: flex; align-items: center; gap: 7px; font-size: 17px; font-weight: 450; color: #1c1c1e; }}
        .action-item svg {{ width: 23px; height: 23px; stroke: #1c1c1e; stroke-width: 1.9; fill: none; }}
        .fp-card-badge {{
            display: flex; align-items: center; gap: 6px; background: #f3f4f6;
            padding: 4px 11px; border-radius: 20px; font-size: 13.5px; font-weight: 700; color: #374151; border: 1px solid #e5e7eb;
        }}
        .fp-mini-logo {{ width: 18px; height: 18px; border-radius: 50%; object-fit: cover; }}
    </style>
    </head>
    <body>
        <div class="threads-card" id="card">
            <div class="left-col">
                <div class="avatar-wrapper">
                    {avatar_html}
                    <div class="plus-badge">+</div>
                </div>
            </div>
            <div class="right-col">
                <div class="header-row">
                    <div class="user-info">
                        <span class="username">{clean_user}</span>
                        <span class="timestamp">{time_str}</span>
                    </div>
                    <div class="top-right-badges">
                        {author_like_html}
                        <svg class="threads-logo" viewBox="0 0 192 192" fill="currentColor">
                            <path d="M141.537 88.988a66.667 66.667 0 0 0-2.518-1.143c-1.482-27.307-16.403-42.94-41.457-43.1h-.34c-14.986 0-27.449 6.396-35.12 18.036l13.779 9.452c5.73-8.695 14.724-10.548 21.348-10.548h.229c8.249.053 14.474 2.452 18.503 7.13 2.932 3.405 4.893 8.111 5.864 14.05-7.314-1.243-15.224-1.626-23.68-1.14-23.82 1.372-39.134 15.265-38.105 34.569.522 9.792 5.4 18.216 13.735 23.719 7.047 4.652 16.124 6.927 25.557 6.412 12.458-.683 22.231-5.436 29.049-14.127 5.178-6.6 8.452-15.153 9.898-25.93 5.937 3.583 10.337 8.298 12.767 13.966 4.132 9.635 4.373 25.468-8.546 38.376-11.319 11.308-24.925 16.2-45.488 16.351-22.809-.169-40.06-7.484-51.275-21.742C35.236 139.966 29.808 120.682 29.605 96c.203-24.682 5.63-43.966 16.133-57.317C56.954 24.425 74.204 17.11 97.013 16.94c22.975.17 40.526 7.52 52.171 21.847 5.71 7.026 10.015 15.86 12.853 26.162l16.147-4.308c-3.44-12.68-8.853-23.606-16.219-32.668C147.036 9.607 125.202.195 97.07 0h-.113C68.882.195 47.292 9.643 32.788 28.08 19.882 44.485 13.224 67.315 13.001 95.932L13 96v.067c.224 28.617 6.882 51.447 19.788 67.854C47.292 182.358 68.882 191.806 96.957 192h.113c24.96-.173 42.554-6.708 57.048-21.19 18.963-18.945 18.392-42.692 12.142-57.27-4.484-10.454-13.033-18.945-24.723-24.552Zm-43.096 40.919c-10.44.588-21.286-4.098-21.82-14.135-.397-7.442 5.296-15.746 22.461-16.735 1.966-.113 3.895-.169 5.79-.169 6.235 0 12.068.604 17.371 1.765-1.978 24.702-13.58 28.713-23.802 29.274Z"/>
                        </svg>
                    </div>
                </div>
                <div class="content-text">{content_text}</div>
                {media_html}
                <div class="footer-bar">
                    <div class="actions-row">
                        <div class="action-item">
                            <svg viewBox="0 0 24 24"><path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z" stroke-linejoin="round"/></svg>
                            <span>{likes_str}</span>
                        </div>
                        <div class="action-item">
                            <svg viewBox="0 0 24 24"><path d="M20.656 17.008a9.993 9.993 0 1 0-3.59 3.615L22 22Z" stroke-linejoin="round"/></svg>
                            <span>{replies_str}</span>
                        </div>
                        <div class="action-item">
                            <svg viewBox="0 0 24 24"><path d="M17 2l4 4-4 4"/><path d="M3 11v-1a4 4 0 0 1 4-4h14"/><path d="M7 22l-4-4 4-4"/><path d="M21 13v1a4 4 0 0 1-4 4H3"/></svg>
                            <span>{reposts_str}</span>
                        </div>
                        <div class="action-item">
                            <svg viewBox="0 0 24 24"><line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2" stroke-linejoin="round"/></svg>
                            <span>{shares_str}</span>
                        </div>
                    </div>
                    {card_owner_badge_html}
                </div>
            </div>
        </div>
    </body>
    </html>
    """

async def render_single_threads_card_playwright(**kwargs):
    from playwright.async_api import async_playwright
    card_idx = kwargs.pop("card_idx", 0)
    html_str = build_threads_card_html(**kwargs)
    out_png = os.path.join(CARDS_DIR, f"hd_threads_card_{card_idx}_{int(time.time()*1000)%100000}.png")

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(viewport={"width": 680, "height": 900}, device_scale_factor=2.5)
        page = await context.new_page()
        await page.set_content(html_str, wait_until="domcontentloaded")
        card_el = await page.query_selector("#card")
        await card_el.screenshot(path=out_png, omit_background=True)
        await browser.close()

    return out_png

async def render_batch_threads_cards_playwright(cards_kwargs_list):
    from playwright.async_api import async_playwright
    out_paths = []
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(viewport={"width": 680, "height": 900}, device_scale_factor=2.5)
        page = await context.new_page()
        for idx, kw in enumerate(cards_kwargs_list):
            c_idx = kw.pop("card_idx", idx)
            html_str = build_threads_card_html(**kw)
            out_png = os.path.join(CARDS_DIR, f"batch_card_{idx}_{c_idx}_{int(time.time()*1000)%100000}.png")
            await page.set_content(html_str, wait_until="domcontentloaded")
            card_el = await page.query_selector("#card")
            await card_el.screenshot(path=out_png, omit_background=True)
            out_paths.append(out_png)
        await browser.close()
    return out_paths

# ==============================================================================
# 3. TẠO LỚP ĐÓNG DẤU BẢN QUYỀN FANPAGE TRÊN KHUNG HÌNH VIDEO (1080x1920)
# ==============================================================================

def create_fanpage_video_watermark_overlay(fanpage_name, fanpage_slogan, fanpage_logo_path, position_mode):
    canvas = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    clean_name = str(fanpage_name).strip()
    if not clean_name or "Không đóng dấu" in str(position_mode):
        out_p = os.path.join(TEMP_DIR, "fp_watermark_empty.png")
        canvas.save(out_p, "PNG")
        return out_p

    draw = ImageDraw.Draw(canvas)
    font_title = get_vn_font(size=32, bold=True)
    font_sub = get_vn_font(size=22, bold=False)

    clean_sub = str(fanpage_slogan).strip() or "Bản quyền thuộc về Fanpage"
    tw1 = draw.textbbox((0, 0), clean_name, font=font_title)[2]
    tw2 = draw.textbbox((0, 0), clean_sub, font=font_sub)[2]
    box_w = max(tw1, tw2) + 165
    box_h = 104

    x1 = (1080 - box_w) // 2
    y1 = (1920 - box_h - 140) if "Dưới" in str(position_mode) else 115
    x2, y2 = x1 + box_w, y1 + box_h

    draw.rounded_rectangle([x1 + 4, y1 + 6, x2 + 4, y2 + 6], radius=52, fill=(0, 0, 0, 110))
    draw.rounded_rectangle([x1, y1, x2, y2], radius=52, fill=(18, 20, 28, 220), outline=(255, 255, 255, 95), width=2)

    av_size = 76
    av_x, av_y = x1 + 16, y1 + 14
    logo_img = None
    if fanpage_logo_path and os.path.exists(str(fanpage_logo_path)):
        try:
            logo_img = Image.open(fanpage_logo_path).convert("RGBA").resize((av_size, av_size), Image.Resampling.LANCZOS)
        except Exception:
            logo_img = None

    if logo_img is None:
        logo_img = Image.new("RGBA", (av_size, av_size), (225, 48, 108, 255))
        d_av = ImageDraw.Draw(logo_img)
        ch = clean_name.lstrip("@")[0].upper() if clean_name.lstrip("@") else "F"
        d_av.text((av_size // 2, av_size // 2), ch, font=get_vn_font(size=34, bold=True), fill=(255, 255, 255, 255), anchor="mm")

    mask = Image.new("L", (av_size, av_size), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, av_size, av_size], fill=255)
    canvas.paste(logo_img, (av_x, av_y), mask)

    text_x = av_x + av_size + 20
    draw.text((text_x, y1 + 18), clean_name, font=font_title, fill=(255, 255, 255, 255))
    draw.text((text_x, y1 + 58), clean_sub, font=font_sub, fill=(255, 205, 110, 245))

    out_p = os.path.join(TEMP_DIR, "fp_watermark_active.png")
    canvas.save(out_p, "PNG")
    return out_p

# ==============================================================================
# 4. HỆ THỐNG DỰNG CLIP VIDEO GỐC BÀI VIẾT & MEME PHẢN ỨNG SIÊU TỐC
# ==============================================================================

def render_post_original_video_clip(post_vid_path, watermark_png, max_dur=15.0, fps=30):
    if not post_vid_path or not os.path.exists(post_vid_path):
        return None

    out_clip = os.path.join(TEMP_DIR, f"post_orig_video_play_{int(time.time())}.mp4")
    orig_dur = get_exact_audio_duration(post_vid_path)
    use_dur = min(float(max_dur), max(1.5, orig_dur)) if orig_dur > 0 else 5.0
    exact_frames = max(45, int(round(use_dur * fps)))

    has_aud = has_audio_stream(post_vid_path)

    vf = (
        f"[0:v]scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=#0b0f19,fps={fps}[bg];"
        f"[1:v]scale=1080:1920[wm];"
        f"[bg][wm]overlay=0:0[v]"
    )

    if has_aud:
        cmd = [
            FFMPEG_EXE, "-y", "-threads", "0",
            "-i", post_vid_path,
            "-loop", "1", "-framerate", str(fps), "-i", watermark_png,
            "-filter_complex", vf,
            "-map", "[v]", "-map", "0:a:0",
            "-frames:v", str(exact_frames), "-t", f"{use_dur:.3f}", "-r", str(fps),
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
            out_clip
        ]
    else:
        cmd = [
            FFMPEG_EXE, "-y", "-threads", "0",
            "-i", post_vid_path,
            "-loop", "1", "-framerate", str(fps), "-i", watermark_png,
            "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
            "-filter_complex", vf,
            "-map", "[v]", "-map", "2:a",
            "-frames:v", str(exact_frames), "-t", f"{use_dur:.3f}", "-r", str(fps),
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
            out_clip
        ]

    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if os.path.exists(out_clip) and os.path.getsize(out_clip) > 1000:
        return out_clip
    return None

BUILTIN_MEME_PRESETS = {
    "Không gắn": None,
    "Meme: Bruh / Cạn lời 💀 (1.3s)": {"title": "BRUH... CẠN LỜI LUÔN!", "sub": "💀💀💀", "color": (25, 25, 35), "freq": 190},
    "Meme: Ảo thật đấy 🤔 (1.4s)": {"title": "ẢO THẬT ĐẤY!", "sub": "🤔❓🤔", "color": (45, 20, 65), "freq": 420},
    "Meme: Chuẩn không cần chỉnh 👏 (1.4s)": {"title": "10 ĐIỂM KHÔNG CÓ NHƯNG!", "sub": "👏🔥💯", "color": (15, 65, 45), "freq": 640},
    "Meme: Cười xỉu 😂 (1.4s)": {"title": "CƯỜI NỘI THƯƠNG HAHA!", "sub": "😂😂🤣", "color": (75, 35, 15), "freq": 520},
}

def render_post_comment_meme_clip(
    meme_preset_name,
    custom_post_meme_file,
    bg_path,
    bg_offset,
    watermark_png,
    seg_idx,
    fps=30
):
    out_meme_mp4 = os.path.join(TEMP_DIR, f"post_meme_clip_{seg_idx}.mp4")

    if custom_post_meme_file and os.path.exists(str(custom_post_meme_file)):
        ext = os.path.splitext(str(custom_post_meme_file))[1].lower()
        if ext in [".mp4", ".mov", ".webm", ".mkv", ".gif"]:
            m_dur = min(3.5, max(1.0, get_exact_audio_duration(custom_post_meme_file)))
            m_frames = max(30, int(round(m_dur * fps)))
            has_aud = has_audio_stream(custom_post_meme_file)
            if bg_path:
                vf = (
                    f"[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps={fps}[bg];"
                    f"[1:v]scale=880:-1,fps={fps}[meme];"
                    f"[bg][meme]overlay=(W-w)/2:(H-h)/2:shortest=1[tmp];"
                    f"[2:v]scale=1080:1920[wm];"
                    f"[tmp][wm]overlay=0:0[v]"
                )
                cmd = [
                    FFMPEG_EXE, "-y", "-threads", "0",
                    "-stream_loop", "-1", "-ss", f"{bg_offset:.2f}", "-i", bg_path,
                    "-i", custom_post_meme_file,
                    "-loop", "1", "-framerate", str(fps), "-i", watermark_png,
                ]
                if not has_aud:
                    cmd += ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo"]
                cmd += [
                    "-filter_complex", vf,
                    "-map", "[v]", "-map", "1:a:0" if has_aud else "3:a",
                    "-frames:v", str(m_frames), "-t", f"{m_dur:.2f}", "-r", str(fps),
                    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
                    out_meme_mp4
                ]
            else:
                vf = (
                    f"color=c=#0f172a:s=1080x1920:r={fps}[bg];"
                    f"[0:v]scale=880:-1,fps={fps}[meme];"
                    f"[bg][meme]overlay=(W-w)/2:(H-h)/2[tmp];"
                    f"[1:v]scale=1080:1920[wm];"
                    f"[tmp][wm]overlay=0:0[v]"
                )
                cmd = [
                    FFMPEG_EXE, "-y", "-threads", "0",
                    "-i", custom_post_meme_file,
                    "-loop", "1", "-framerate", str(fps), "-i", watermark_png,
                ]
                if not has_aud:
                    cmd += ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo"]
                cmd += [
                    "-filter_complex", vf,
                    "-map", "[v]", "-map", "0:a:0" if has_aud else "2:a",
                    "-frames:v", str(m_frames), "-t", f"{m_dur:.2f}", "-r", str(fps),
                    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
                    out_meme_mp4
                ]
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if os.path.exists(out_meme_mp4) and os.path.getsize(out_meme_mp4) > 1000:
                return out_meme_mp4, m_dur
        else:
            meme_card_png = os.path.join(TEMP_DIR, f"custom_img_meme_{seg_idx}.png")
            im = Image.open(custom_post_meme_file).convert("RGBA")
            im.thumbnail((860, 860), Image.Resampling.LANCZOS)
            card = Image.new("RGBA", (im.width + 24, im.height + 24), (255, 255, 255, 250))
            card.alpha_composite(im, dest=(12, 12))
            card.save(meme_card_png, "PNG")
            return build_image_meme_reaction_segment(meme_card_png, 380, 1.35, bg_path, bg_offset, watermark_png, out_meme_mp4, fps)

    preset = BUILTIN_MEME_PRESETS.get(str(meme_preset_name))
    if not preset:
        return None, 0.0

    meme_png = os.path.join(TEMP_DIR, f"preset_meme_{seg_idx}.png")
    card = Image.new("RGBA", (860, 320), (0, 0, 0, 0))
    draw = ImageDraw.Draw(card)
    c_rgb = preset["color"]
    draw.rounded_rectangle([8, 10, 852, 312], radius=36, fill=(0, 0, 0, 120))
    draw.rounded_rectangle([0, 0, 844, 302], radius=36, fill=(c_rgb[0], c_rgb[1], c_rgb[2], 245), outline=(255, 230, 90, 255), width=5)
    draw.text((422, 115), preset["title"], font=get_vn_font(size=42, bold=True), fill=(255, 240, 100, 255), anchor="mm")
    draw.text((422, 210), preset["sub"], font=get_vn_font(size=48, bold=True), fill=(255, 255, 255, 255), anchor="mm")
    card.save(meme_png, "PNG")

    return build_image_meme_reaction_segment(meme_png, preset["freq"], 1.35, bg_path, bg_offset, watermark_png, out_meme_mp4, fps)

def build_image_meme_reaction_segment(meme_png, sound_freq, dur, bg_path, bg_offset, watermark_png, out_mp4, fps=30):
    sfx_wav = out_mp4 + "_sfx.wav"
    subprocess.run([
        FFMPEG_EXE, "-y", "-f", "lavfi",
        "-i", f"sine=frequency={sound_freq}:duration=0.28",
        "-af", f"afade=t=in:st=0:d=0.02,afade=t=out:st=0.12:d=0.16,apad=whole_dur={dur:.2f},volume=0.42",
        "-ar", "44100", "-ac", "2", sfx_wav
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    exact_frames = int(round(dur * fps))
    if bg_path:
        vf = (
            f"[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps={fps}[bg];"
            f"[1:v]scale=840:-1[meme];"
            f"[bg][meme]overlay=x='(W-w)/2':y='(H-h)/2 + 12*sin(t*18)'[tmp];"
            f"[2:v]scale=1080:1920[wm];"
            f"[tmp][wm]overlay=0:0[v]"
        )
        cmd = [
            FFMPEG_EXE, "-y", "-threads", "0",
            "-stream_loop", "-1", "-ss", f"{bg_offset:.2f}", "-i", bg_path,
            "-loop", "1", "-framerate", str(fps), "-i", meme_png,
            "-loop", "1", "-framerate", str(fps), "-i", watermark_png,
            "-i", sfx_wav,
            "-filter_complex", vf,
            "-map", "[v]", "-map", "3:a",
            "-frames:v", str(exact_frames), "-t", f"{dur:.2f}", "-r", str(fps),
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
            out_mp4
        ]
    else:
        vf = (
            f"color=c=#0f172a:s=1080x1920:r={fps},drawgrid=w=120:h=120:t=2:c=#1e293b@0.8[bg];"
            f"[0:v]scale=840:-1[meme];"
            f"[bg][meme]overlay=x='(W-w)/2':y='(H-h)/2 + 12*sin(t*18)'[tmp];"
            f"[1:v]scale=1080:1920[wm];"
            f"[tmp][wm]overlay=0:0[v]"
        )
        cmd = [
            FFMPEG_EXE, "-y", "-threads", "0",
            "-loop", "1", "-framerate", str(fps), "-i", meme_png,
            "-loop", "1", "-framerate", str(fps), "-i", watermark_png,
            "-i", sfx_wav,
            "-filter_complex", vf,
            "-map", "[v]", "-map", "2:a",
            "-frames:v", str(exact_frames), "-t", f"{dur:.2f}", "-r", str(fps),
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
            out_mp4
        ]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
    return out_mp4, dur

# ==============================================================================
# 5. BỘ QUÉT V11.5: ĐỊNH VỊ CHÍNH XÁC BÀI ĐĂNG CHÍNH LÊN ĐẦU + CÁC CMT THEO SAU
# ==============================================================================

def parse_like_string_to_int(val):
    if val is None:
        return 0
    s = str(val).strip().upper().replace(",", ".")
    try:
        if "K" in s:
            return int(float(s.replace("K", "").strip()) * 1000)
        if "M" in s or "TR" in s:
            return int(float(re.sub(r'[A-Z]+', '', s).strip()) * 1000000)
        nums = re.findall(r'\d+', s)
        return int(nums[0]) if nums else 0
    except Exception:
        return 0

def extract_post_item_from_dict(post_obj, collected_comments, collected_video_urls, is_containing_branch=False):
    if not isinstance(post_obj, dict):
        return
    vid_vers = post_obj.get("video_versions")
    if isinstance(vid_vers, list):
        for vv in vid_vers:
            if isinstance(vv, dict) and vv.get("url"):
                v_url = str(vv["url"]).replace("\\/", "/")
                if v_url.startswith("http") and v_url not in collected_video_urls:
                    collected_video_urls.append(v_url)

    user_info = post_obj.get("user")
    caption_info = post_obj.get("caption")
    if isinstance(user_info, dict) and isinstance(caption_info, dict):
        uname = user_info.get("username")
        av_url = user_info.get("profile_pic_url") or ""
        ctext = caption_info.get("text") or ""
        like_count = post_obj.get("like_count")
        post_code = str(post_obj.get("code") or "")

        media_url = ""
        img_vers = post_obj.get("image_versions2")
        if isinstance(img_vers, dict) and isinstance(img_vers.get("candidates"), list):
            cands = img_vers["candidates"]
            if cands and isinstance(cands[0], dict):
                media_url = cands[0].get("url") or ""

        if uname and (ctext.strip() or media_url or vid_vers):
            likes_int = parse_like_string_to_int(like_count) if like_count is not None else ((abs(hash(uname)) % 180) + 15)
            collected_comments.append({
                "user": str(uname).strip(),
                "text": str(ctext).strip() or "Xem hết video này nhé mọi người!",
                "avatar_url": str(av_url),
                "media_url": str(media_url),
                "has_video": bool(vid_vers),
                "likes": likes_int,
                "code": post_code,
                "is_containing": is_containing_branch
            })

def parse_threads_json_strictly_for_post(obj, collected_comments, collected_video_urls, in_containing=False):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ["related_threads", "suggested_users", "other_threads", "recommendations"]:
                continue
            if k == "containing_thread":
                parse_threads_json_strictly_for_post(v, collected_comments, collected_video_urls, in_containing=True)
            elif k in ["reply_threads", "thread_items", "edges", "node"]:
                if isinstance(v, list):
                    for elem in v:
                        if isinstance(elem, dict) and "post" in elem:
                            extract_post_item_from_dict(elem["post"], collected_comments, collected_video_urls, is_containing_branch=in_containing)
                        else:
                            parse_threads_json_strictly_for_post(elem, collected_comments, collected_video_urls, in_containing=in_containing)
                elif isinstance(v, dict):
                    parse_threads_json_strictly_for_post(v, collected_comments, collected_video_urls, in_containing=in_containing)
            else:
                if k == "post" and isinstance(v, dict):
                    extract_post_item_from_dict(v, collected_comments, collected_video_urls, is_containing_branch=in_containing)
                else:
                    parse_threads_json_strictly_for_post(v, collected_comments, collected_video_urls, in_containing=in_containing)
    elif isinstance(obj, list):
        for item in obj:
            parse_threads_json_strictly_for_post(item, collected_comments, collected_video_urls, in_containing=in_containing)

def extract_mp4_urls_from_raw_html(raw_html, collected_video_urls):
    unescaped = raw_html.replace("\\/", "/").replace("\\u0026", "&").replace("&amp;", "&")
    pattern = r'https://[^\s"\'<>\\]+\.mp4(?:\?[^\s"\'<>\\]+)?'
    matches = re.findall(pattern, unescaped)
    for m in matches:
        clean_m = m.rstrip("\\").rstrip('"').rstrip("'")
        if clean_m not in collected_video_urls:
            collected_video_urls.append(clean_m)

def download_threads_post_video_robust(video_urls_list, saved_binary_buffers, page_url):
    out_vid_path = os.path.join(TEMP_DIR, f"threads_post_video_{int(time.time())}.mp4")

    for buf in saved_binary_buffers:
        if len(buf) > 30000:
            with open(out_vid_path, "wb") as f:
                f.write(buf)
            if get_exact_audio_duration(out_vid_path) > 0.5:
                return out_vid_path

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
        "Accept": "*/*",
        "Referer": "https://www.threads.net/",
        "Origin": "https://www.threads.net",
    }
    for v_url in video_urls_list:
        try:
            r = requests.get(v_url, headers=headers, stream=True, timeout=20)
            if r.status_code in [200, 206]:
                with open(out_vid_path, "wb") as f:
                    for chunk in r.iter_content(chunk_size=131072):
                        if chunk:
                            f.write(chunk)
                if os.path.exists(out_vid_path) and os.path.getsize(out_vid_path) > 25000:
                    if get_exact_audio_duration(out_vid_path) > 0.5:
                        return out_vid_path
        except Exception:
            continue

    if HAS_YTDLP and page_url and page_url.startswith("http"):
        for try_url in [page_url, page_url.replace("threads.com", "threads.net")]:
            try:
                ydl_opts = {
                    "outtmpl": out_vid_path,
                    "format": "best[ext=mp4]/best",
                    "quiet": True,
                    "no_warnings": True,
                    "http_headers": headers
                }
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    ydl.download([try_url])
                if os.path.exists(out_vid_path) and os.path.getsize(out_vid_path) > 25000:
                    return out_vid_path
            except Exception:
                continue

    return None

async def harvest_visible_dom_comments(page, dom_collected_list, seen_dom_keys):
    try:
        dom_items = await page.evaluate("""
            () => {
                const results = [];
                let hitBoundary = false;
                const allDivs = document.querySelectorAll('div, span, h2, h3');
                let boundaryY = 999999;

                for (const el of allDivs) {
                    const t = (el.innerText || '').trim();
                    if (/^(Thêm từ|More from|Gợi ý cho bạn|Suggested for you)/i.test(t) && t.length < 65) {
                        const rect = el.getBoundingClientRect();
                        if (rect.top + window.scrollY > 250) {
                            boundaryY = Math.min(boundaryY, rect.top + window.scrollY);
                            hitBoundary = true;
                        }
                    }
                }

                const containers = document.querySelectorAll('[data-pressable-container="true"]');
                for (const node of containers) {
                    const rect = node.getBoundingClientRect();
                    const absY = rect.top + window.scrollY;
                    if (absY >= boundaryY) {
                        continue;
                    }
                    const txt = (node.innerText || '').trim();
                    const imgs = Array.from(node.querySelectorAll('img')).map(i => i.src || '');
                    const links = Array.from(node.querySelectorAll('a')).map(a => a.href || '');
                    results.push({
                        text: txt,
                        av: imgs[0] || '',
                        media: imgs[1] || '',
                        has_ext_link: links.some(l => l && !l.includes('threads.net') && !l.includes('threads.com') && !l.startsWith('javascript'))
                    });
                }
                return { items: results, hitBoundary: hitBoundary };
            }
        """)
        for d_it in dom_items.get("items", []):
            lines = [l.strip() for l in d_it["text"].splitlines() if l.strip()]
            if len(lines) >= 2:
                u_cand = lines[0].split()[0]
                body_lines = []
                detected_likes = (abs(hash(u_cand)) % 140) + 15
                for l in lines[1:]:
                    if re.match(r'^\d+(\.\d+)?[KkMm]?$', l):
                        detected_likes = parse_like_string_to_int(l)
                    elif not re.match(r'^(\d+\s*(?:giờ|phút|ngày|tuần|h|m|d|w)|\d+\s*(?:lượt thích|likes?|trả lời|replies))$', l.lower()):
                        body_lines.append(l)
                joined_txt = " ".join(body_lines)
                if d_it.get("has_ext_link"):
                    joined_txt += " https://shopping.link"
                if joined_txt or d_it.get("media"):
                    k = get_item_key(u_cand, joined_txt)
                    if k not in seen_dom_keys:
                        seen_dom_keys.add(k)
                        dom_collected_list.append({
                            "user": u_cand,
                            "text": joined_txt,
                            "avatar_url": d_it.get("av", ""),
                            "media_url": d_it.get("media", ""),
                            "likes": detected_likes,
                            "code": "",
                            "is_containing": (len(dom_collected_list) == 0)
                        })
        return dom_items.get("hitBoundary", False)
    except Exception:
        return False

def identify_and_pin_main_post_first(merged_items, target_author, target_shortcode, og_desc_text, og_image_url):
    """
    Đảm bảo 100% Bài viết chính (Main Post) của đường link đã sao chép LUÔN ĐƯỢC ĐƯA LÊN ĐẦU TIÊN (Vị trí Số 1),
    sau đó mới đến các bình luận trong bài viết đó!
    """
    if not merged_items:
        return None, []

    main_idx = -1

    # Ưu tiên 1: Khớp chính xác mã Shortcode bài viết từ URL (VD: /post/C_abc123)
    if target_shortcode:
        for i, it in enumerate(merged_items):
            if it.get("code") and str(it["code"]) == str(target_shortcode):
                main_idx = i
                break

    # Ưu tiên 2: Nằm trong nhánh containing_thread (luồng bài viết gốc) và khớp tên tác giả trên URL
    if main_idx == -1 and target_author:
        t_auth = target_author.lower().lstrip("@")
        for i, it in enumerate(merged_items):
            if it.get("is_containing") and it["user"].lower().lstrip("@") == t_auth:
                main_idx = i
                break
        if main_idx == -1:
            for i, it in enumerate(merged_items):
                if it["user"].lower().lstrip("@") == t_auth:
                    main_idx = i
                    break

    # Ưu tiên 3: Khớp với nội dung thẻ Meta og:description của trang bài viết
    if main_idx == -1 and og_desc_text:
        clean_og = og_desc_text.strip().lower()[:35]
        for i, it in enumerate(merged_items):
            if clean_og and clean_og in it["text"].lower():
                main_idx = i
                break

    # Ưu tiên 4: Thuộc nhánh containing_thread đầu tiên
    if main_idx == -1:
        for i, it in enumerate(merged_items):
            if it.get("is_containing"):
                main_idx = i
                break

    if main_idx != -1:
        main_post = merged_items[main_idx]
        comments_list = [it for i, it in enumerate(merged_items) if i != main_idx]
        return main_post, comments_list

    # Dự phòng: Nếu trang chỉ trả về danh sách reply mà ẩn mất post gốc, dựng Bài viết chính từ thẻ Meta og:description
    if og_desc_text and len(og_desc_text.strip()) > 3:
        synth_user = target_author if target_author else merged_items[0]["user"]
        main_post = {
            "user": synth_user,
            "text": og_desc_text.strip(),
            "avatar_url": og_image_url or merged_items[0].get("avatar_url", ""),
            "media_url": "",
            "likes": 520,
            "code": target_shortcode or "",
            "is_containing": True
        }
        return main_post, merged_items

    return merged_items[0], merged_items[1:]

async def extract_real_threads_comments_and_video(
    url,
    raw_pasted_text,
    block_shopping_links,
    scroll_depth_passes,
    section_focus_mode,
    auto_check_limit,
    fp_name,
    fp_logo,
    embed_wm
):
    global EXTRACTED_META, ITEM_CUSTOM_MEMES, EXTRACTED_POST_VIDEO_PATH
    EXTRACTED_META.clear()
    ITEM_CUSTOM_MEMES.clear()
    EXTRACTED_POST_VIDEO_PATH = None

    initial_json_items = []
    scrolled_graphql_items = []
    dom_extracted_items = []
    seen_dom_keys = set()
    discovered_video_urls = []
    captured_video_buffers = []

    target_author, target_shortcode = parse_threads_url_info(url)
    og_description_caption = ""
    og_avatar_url = ""
    max_scrolls = int(scroll_depth_passes or 8)

    if url and url.strip().startswith("http"):
        clean_url = url.strip()
        try:
            from playwright.async_api import async_playwright
            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=True)
                context = await browser.new_context(
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
                    viewport={"width": 920, "height": 1400}
                )
                page = await context.new_page()

                async def handle_response(resp):
                    try:
                        r_url = resp.url
                        c_type = resp.headers.get("content-type", "").lower()
                        if (".mp4" in r_url or "video/" in c_type) and r_url.startswith("http"):
                            if r_url not in discovered_video_urls:
                                discovered_video_urls.append(r_url)
                            body_bytes = await resp.body()
                            if body_bytes and len(body_bytes) > 40000:
                                captured_video_buffers.append(body_bytes)
                        elif ("graphql" in r_url or "api/v1" in r_url) and "json" in c_type:
                            txt_json = await resp.text()
                            if "reply_threads" in txt_json or "thread_items" in txt_json or "caption" in txt_json:
                                data = json.loads(txt_json)
                                parse_threads_json_strictly_for_post(data, scrolled_graphql_items, discovered_video_urls)
                    except Exception:
                        pass

                page.on("response", lambda r: asyncio.ensure_future(handle_response(r)))

                await page.goto(clean_url, wait_until="domcontentloaded", timeout=28000)
                await page.wait_for_timeout(2000)

                try:
                    await page.evaluate("""
                        () => {
                            const vids = document.querySelectorAll('video');
                            vids.forEach(v => { v.muted = true; v.play().catch(() => {}); });
                        }
                    """)
                    await page.wait_for_timeout(900)
                except Exception:
                    pass

                vid_elements = await page.query_selector_all("video")
                for v_el in vid_elements[:2]:
                    for attr in ["src", "currentSrc"]:
                        v_src = await v_el.get_attribute(attr) if attr == "src" else await v_el.evaluate("el => el.currentSrc")
                        if v_src and str(v_src).startswith("http") and not str(v_src).startswith("blob:"):
                            if v_src not in discovered_video_urls:
                                discovered_video_urls.append(v_src)

                # Đọc HTML ban đầu (Trước khi cuộn) -> Đảm bảo lấy chính xác Bài viết chính ở đầu trang!
                html_initial = await page.content()
                soup = BeautifulSoup(html_initial, "html.parser")

                og_desc_tag = soup.find("meta", property="og:description")
                if og_desc_tag and og_desc_tag.get("content"):
                    raw_og = str(og_desc_tag["content"]).strip()
                    # Lọc bỏ phần tiêu đề phụ của Threads nếu có
                    og_description_caption = re.sub(r'^.*?on Threads:\s*["“]?', '', raw_og).rstrip('”"')

                og_img_tag = soup.find("meta", property="og:image")
                if og_img_tag and og_img_tag.get("content"):
                    og_avatar_url = str(og_img_tag["content"]).strip()

                for meta_prop in ["og:video", "og:video:secure_url", "og:video:url"]:
                    m_tag = soup.find("meta", property=meta_prop)
                    if m_tag and m_tag.get("content"):
                        v_u = m_tag["content"].replace("\\/", "/")
                        if v_u.startswith("http") and v_u not in discovered_video_urls:
                            discovered_video_urls.append(v_u)

                for script_tag in soup.find_all("script"):
                    s_txt = script_tag.string or ""
                    if not s_txt:
                        continue
                    if script_tag.get("type") == "application/json" or "containing_thread" in s_txt or "reply_threads" in s_txt:
                        if target_shortcode and (target_shortcode not in s_txt) and ("reply_threads" not in s_txt):
                            continue
                        try:
                            data = json.loads(s_txt)
                            parse_threads_json_strictly_for_post(data, initial_json_items, discovered_video_urls)
                        except Exception:
                            pass
                    if ".mp4" in s_txt and (not target_shortcode or target_shortcode in s_txt):
                        extract_mp4_urls_from_raw_html(s_txt, discovered_video_urls)

                # Thu hoạch DOM nhịp 0 (Đầu trang - Chứa Bài viết chính)
                await harvest_visible_dom_comments(page, dom_extracted_items, seen_dom_keys)

                # Cuộn sâu xuống đoạn giữa & cuối để lấy nhiều bình luận
                for step_i in range(max_scrolls):
                    try:
                        await page.evaluate("""
                            () => {
                                const spans = document.querySelectorAll('span, div[role="button"]');
                                for (const s of spans) {
                                    const t = (s.innerText || '').trim();
                                    if (/^(Xem thêm|View more|Hiển thị thêm|Show more)/i.test(t) && t.length < 40) {
                                        s.click();
                                    }
                                }
                            }
                        """)
                    except Exception:
                        pass

                    await page.mouse.wheel(0, 950)
                    await page.wait_for_timeout(650)
                    hit_end = await harvest_visible_dom_comments(page, dom_extracted_items, seen_dom_keys)
                    if hit_end and step_i >= 3:
                        break

                await browser.close()
        except Exception:
            pass

        EXTRACTED_POST_VIDEO_PATH = download_threads_post_video_robust(
            discovered_video_urls, captured_video_buffers, clean_url
        )

    # Hợp nhất theo đúng thứ tự ưu tiên: HTML Gốc Ban Đầu (Chứa Bài viết chính) -> DOM Nhịp 0..N -> GraphQL Cuộn
    merged_raw_items = []
    seen_merge = set()
    for src_list in [initial_json_items, dom_extracted_items, scrolled_graphql_items]:
        for it in src_list:
            k = get_item_key(it["user"], it["text"])
            if k not in seen_merge and (len(it["text"].strip()) > 0 or it.get("media_url")):
                seen_merge.add(k)
                merged_raw_items.append(it)

    if raw_pasted_text and raw_pasted_text.strip():
        blocks = [b.strip() for b in re.split(r'\n\s*\n|\n', raw_pasted_text.strip()) if b.strip()]
        for idx, b in enumerate(blocks):
            if ":" in b and len(b.split(":")[0]) < 30:
                u, txt = b.split(":", 1)
                merged_raw_items.append({"user": u.strip(), "text": txt.strip(), "avatar_url": "", "media_url": "", "likes": 85 - idx * 2, "code": "", "is_containing": False})
            else:
                merged_raw_items.append({"user": f"user_{idx+1}", "text": b.strip(), "avatar_url": "", "media_url": "", "likes": 45, "code": "", "is_containing": False})

    if not merged_raw_items:
        return (
            gr.update(),
            None,
            EXTRACTED_POST_VIDEO_PATH,
            "⚠️ Không tìm thấy bình luận hợp lệ. Bạn có thể tăng số nhịp cuộn hoặc dán nhanh bình luận vào ô bên dưới!"
        )

    # ĐỊNH VỊ CHÍNH XÁC BÀI ĐĂNG CHÍNH (MAIN POST) VÀ ĐƯA LÊN VỊ TRÍ ĐẦU TIÊN (SỐ 1)!
    main_post_item, comment_candidates = identify_and_pin_main_post_first(
        merged_raw_items, target_author, target_shortcode, og_description_caption, og_avatar_url
    )

    # Lọc bỏ các bình luận gắn link giỏ hàng (Bài đăng chính luôn được giữ nguyên ở đầu)
    skipped_shopping_count = 0
    clean_comments = []
    for c_it in comment_candidates:
        if block_shopping_links and is_shopping_or_link_spam_comment(c_it["text"]):
            skipped_shopping_count += 1
            continue
        clean_comments.append(c_it)

    # Xử lý thứ tự của các bình luận (Từ vị trí Số 2 trở đi)
    total_cmts = len(clean_comments)
    if total_cmts >= 5 and "Ưu tiên Đoạn Giữa" in str(section_focus_mode):
        start_mid = max(2, int(total_cmts * 0.20))
        end_mid = max(start_mid + 3, int(total_cmts * 0.85))
        mid_section = clean_comments[start_mid:end_mid]
        top_section = clean_comments[:start_mid]
        tail_section = clean_comments[end_mid:]
        ordered_comments = mid_section + tail_section + top_section
    elif total_cmts >= 5 and "Chỉ lấy từ Đoạn Giữa trở đi" in str(section_focus_mode):
        skip_n = max(2, int(total_cmts * 0.22))
        ordered_comments = clean_comments[skip_n:] + clean_comments[:skip_n]
    else:
        ordered_comments = clean_comments

    # Bài đăng chính LUÔN LUÔN ở vị trí đầu tiên (Index 0), theo sau là các bình luận
    final_items_list = [main_post_item] + ordered_comments
    author_av = main_post_item.get("avatar_url", "")
    max_auto_check = int(auto_check_limit or 10)

    unique_rows = []
    for idx_row, item in enumerate(final_items_list):
        cu = item["user"].strip()
        ct = item["text"].strip()
        key = get_item_key(cu, ct)
        order_num = idx_row + 1
        is_main = (idx_row == 0)
        role = "Bài đăng chính" if is_main else f"Bình luận #{idx_row}"
        has_orig_media = bool(item.get("media_url"))
        likes_val = int(item.get("likes", 52))

        EXTRACTED_META[key] = {
            "avatar_url": item.get("avatar_url", ""),
            "media_url": item.get("media_url", ""),
            "author_avatar_url": author_av,
            "likes": str(likes_val),
            "time": "Bài gốc" if is_main else f"{(order_num % 6) + 1} ngày"
        }

        should_check = True if (idx_row < max_auto_check) else False

        unique_rows.append([
            order_num,
            should_check,
            role,
            cu,
            ct,
            likes_val,
            "Ảnh gốc từ Threads" if has_orig_media else "Trống",
            "Không gắn"
        ])

    first_key = get_item_key(unique_rows[0][3], unique_rows[0][4])
    meta0 = EXTRACTED_META.get(first_key, {})
    first_card = await render_single_threads_card_playwright(
        username=unique_rows[0][3],
        content_text=unique_rows[0][4],
        time_str=meta0.get("time", "Bài gốc"),
        likes_str=str(unique_rows[0][5]),
        avatar_src=meta0.get("avatar_url", ""),
        media_src=meta0.get("media_url", ""),
        author_avatar_src=meta0.get("author_avatar_url", ""),
        fanpage_name=fp_name,
        fanpage_logo_src=fp_logo,
        embed_watermark_in_card=embed_wm,
        card_idx=0
    )

    vid_msg = " | 🎥 Đã tải Video gốc" if (EXTRACTED_POST_VIDEO_PATH and os.path.exists(EXTRACTED_POST_VIDEO_PATH)) else ""
    spam_msg = f" | 🛡️ Đã chặn {skipped_shopping_count} cmt giỏ hàng" if skipped_shopping_count > 0 else ""
    status = (
        f"✅ Đã ghim Bài đăng chính (@{unique_rows[0][3]}) lên Vị trí Số 1, theo sau là {len(unique_rows)-1} bình luận trong bài viết"
        f"{spam_msg}{vid_msg}!"
    )
    return unique_rows, first_card, EXTRACTED_POST_VIDEO_PATH, status

# ==============================================================================
# 6. BỘ CÔNG CỤ CHỌN / BỎ CHỌN NHANH & LỌC BÌNH LUẬN TRÊN BẢNG
# ==============================================================================

def reindex_table_rows(rows):
    for i, r in enumerate(rows):
        if len(r) >= 1:
            r[0] = i + 1
    return rows

def focus_middle_comments_on_current_table(table_data):
    """Đẩy ngay các bình luận nằm ở Đoạn Giữa lên ngay sau Bài đăng chính (Bài đăng chính luôn giữ ở Số 1)"""
    rows = table_data.values.tolist() if hasattr(table_data, "values") else (table_data or [])
    if len(rows) <= 4:
        return rows, "💡 Bảng hiện có ít bình luận nên đã hiển thị đầy đủ!"

    main_rows = [r for r in rows if "Bài đăng" in str(r[2])]
    cmts = [r for r in rows if "Bài đăng" not in str(r[2])]

    n = len(cmts)
    mid_start = max(1, int(n * 0.25))
    mid_end = max(mid_start + 2, int(n * 0.80))

    new_cmts = cmts[mid_start:mid_end] + cmts[mid_end:] + cmts[:mid_start]
    combined = reindex_table_rows(main_rows + new_cmts)
    return combined, f"🎯 Đã giữ Bài đăng chính ở Số 1 và đưa cụm bình luận Đoạn Giữa (từ #{mid_start+1} đến #{mid_end}) lên kế tiếp!"

def bulk_select_top_n_comments(table_data, n_keep):
    rows = table_data.values.tolist() if hasattr(table_data, "values") else (table_data or [])
    limit = int(n_keep or 8)
    for idx, r in enumerate(rows):
        if len(r) >= 2:
            r[1] = True if idx < limit else False
    return rows, f"✅ Đã tích chọn Bài đăng chính và {max(0, min(limit, len(rows)) - 1)} bình luận đầu tiên!"

def bulk_toggle_all_comments(table_data, select_state=True):
    rows = table_data.values.tolist() if hasattr(table_data, "values") else (table_data or [])
    for idx, r in enumerate(rows):
        if len(r) >= 2:
            # Khi bỏ chọn tất cả bình luận để tự tích tay, vẫn giữ tích chọn cho Bài đăng chính ở Số 1
            if not select_state and idx == 0 and "Bài đăng" in str(r[2]):
                r[1] = True
            else:
                r[1] = bool(select_state)
    msg = "✅ Đã tích chọn tất cả các dòng!" if select_state else "⬜ Đã giữ lại Bài đăng chính ở Số 1 và bỏ tích các bình luận — hãy tích [✓] vào các bình luận bạn muốn giữ!"
    return rows, msg

def delete_unchecked_comments(table_data):
    rows = table_data.values.tolist() if hasattr(table_data, "values") else (table_data or [])
    kept = [r for r in rows if len(r) >= 2 and (str(r[1]).lower() in ["true", "1", "yes", "✓"] or "Bài đăng" in str(r[2]))]
    if not kept and rows:
        return rows, "⚠️ Hãy tích chọn ít nhất 1 dòng muốn giữ!"
    removed_count = len(rows) - len(kept)
    kept = reindex_table_rows(kept)
    return kept, f"🗑️ Đã xóa {removed_count} bình luận không chọn! Giữ lại Bài đăng chính ở đầu và {len(kept)-1} bình luận đã chọn."

def remove_shopping_links_from_current_table(table_data):
    rows = table_data.values.tolist() if hasattr(table_data, "values") else (table_data or [])
    if not rows:
        return rows, "⚠️ Bảng đang trống!"

    cleaned = []
    removed = 0
    for r in rows:
        role = str(r[2]) if len(r) > 2 else ""
        txt = str(r[4]) if len(r) > 4 else ""
        if "Bài đăng" not in role and is_shopping_or_link_spam_comment(txt):
            removed += 1
            continue
        cleaned.append(r)

    cleaned = reindex_table_rows(cleaned)
    return cleaned, f"🛡️ Đã lọc bỏ {removed} bình luận gắn link giỏ hàng! Còn lại {len(cleaned)} mục sạch."

# ==============================================================================
# 7. BỘ SẮP XẾP THÔNG MINH (LUÔN GIỮ BÀI ĐĂNG CHÍNH Ở ĐẦU TIÊN)
# ==============================================================================

HUMOR_SLANG_KEYWORDS = [
    "haha", "hihi", "hehe", "kaka", "cười", "xỉu", "vl", "vãi", "má", "mẹ", "bố",
    "ông", "bà", "ảo", "lú", "khóc", "thề", "chịu", "cạn lời", "tưởng", "đỉnh",
    "quá", "thật", "nhỉ", "nha", "nhé", "luôn", "á", "ơi", "trời", "đất", "😂", "🤣", "💀", "😭"
]

def calculate_humor_punchy_score(row):
    text = str(row[4]).strip() if len(row) > 4 else ""
    if is_shopping_or_link_spam_comment(text):
        return -9999.0
    likes_num = parse_like_string_to_int(row[5]) if len(row) > 5 else 0
    has_meme_img = (len(row) > 6 and str(row[6]).strip() not in ["", "Trống"])

    words = text.split()
    w_count = len(words)
    if w_count == 0:
        return -999.0

    if 3 <= w_count <= 18:
        brevity_score = 130.0 - abs(w_count - 9) * 3.5
    elif 19 <= w_count <= 30:
        brevity_score = 65.0 - (w_count - 18) * 3.0
    elif w_count < 3:
        brevity_score = 50.0
    else:
        brevity_score = max(0.0, 30.0 - (w_count - 30) * 1.5)

    low_txt = text.lower()
    humor_hits = sum(1 for kw in HUMOR_SLANG_KEYWORDS if kw in low_txt)
    humor_bonus = min(90.0, humor_hits * 22.0)
    meme_bonus = 45.0 if has_meme_img else 0.0
    like_bonus = min(60.0, math.log10(max(1, likes_num)) * 18.0)

    return brevity_score + humor_bonus + meme_bonus + like_bonus

async def sort_comments_by_most_likes(table_data, keep_main_post_first, fp_name, fp_logo, embed_wm):
    rows = table_data.values.tolist() if hasattr(table_data, "values") else (table_data or [])
    if not rows:
        return rows, 0, None, "⚠️ Bảng đang trống!"

    rows = [r for r in rows if ("Bài đăng" in str(r[2])) or not is_shopping_or_link_spam_comment(r[4] if len(r) > 4 else "")]
    main_rows = [r for r in rows if "Bài đăng" in str(r[2])]
    other_rows = [r for r in rows if "Bài đăng" not in str(r[2])]

    if keep_main_post_first and main_rows:
        other_rows.sort(key=lambda r: parse_like_string_to_int(r[5] if len(r) > 5 else 0), reverse=True)
        sorted_rows = main_rows + other_rows
    else:
        sorted_rows = sorted(rows, key=lambda r: parse_like_string_to_int(r[5] if len(r) > 5 else 0), reverse=True)

    sorted_rows = reindex_table_rows(sorted_rows)

    top_user, top_txt, top_likes = sorted_rows[0][3], sorted_rows[0][4], sorted_rows[0][5]
    key0 = get_item_key(top_user, top_txt)
    meta0 = EXTRACTED_META.get(key0, {})
    custom0 = ITEM_CUSTOM_MEMES.get(key0, {})
    card_path = await render_single_threads_card_playwright(
        username=top_user,
        content_text=top_txt,
        time_str=meta0.get("time", "Bài gốc"),
        likes_str=str(top_likes),
        avatar_src=meta0.get("avatar_url", ""),
        media_src=custom0.get("in_card_img") or meta0.get("media_url", ""),
        author_avatar_src=meta0.get("author_avatar_url", ""),
        fanpage_name=fp_name,
        fanpage_logo_src=fp_logo,
        embed_watermark_in_card=embed_wm,
        card_idx=0
    )
    return sorted_rows, 0, card_path, "❤️ Đã giữ Bài đăng chính ở Số 1 và xếp các bình luận NHIỀU TIM NHẤT ngay phía sau!"

async def sort_comments_by_short_and_funny(table_data, keep_main_post_first, fp_name, fp_logo, embed_wm):
    rows = table_data.values.tolist() if hasattr(table_data, "values") else (table_data or [])
    if not rows:
        return rows, 0, None, "⚠️ Bảng đang trống!"

    rows = [r for r in rows if ("Bài đăng" in str(r[2])) or not is_shopping_or_link_spam_comment(r[4] if len(r) > 4 else "")]
    main_rows = [r for r in rows if "Bài đăng" in str(r[2])]
    other_rows = [r for r in rows if "Bài đăng" not in str(r[2])]

    if keep_main_post_first and main_rows:
        other_rows.sort(key=calculate_humor_punchy_score, reverse=True)
        sorted_rows = main_rows + other_rows
    else:
        sorted_rows = sorted(rows, key=calculate_humor_punchy_score, reverse=True)

    sorted_rows = reindex_table_rows(sorted_rows)

    top_user, top_txt, top_likes = sorted_rows[0][3], sorted_rows[0][4], sorted_rows[0][5]
    key0 = get_item_key(top_user, top_txt)
    meta0 = EXTRACTED_META.get(key0, {})
    custom0 = ITEM_CUSTOM_MEMES.get(key0, {})
    card_path = await render_single_threads_card_playwright(
        username=top_user,
        content_text=top_txt,
        time_str=meta0.get("time", "Bài gốc"),
        likes_str=str(top_likes),
        avatar_src=meta0.get("avatar_url", ""),
        media_src=custom0.get("in_card_img") or meta0.get("media_url", ""),
        author_avatar_src=meta0.get("author_avatar_url", ""),
        fanpage_name=fp_name,
        fanpage_logo_src=fp_logo,
        embed_watermark_in_card=embed_wm,
        card_idx=0
    )
    return sorted_rows, 0, card_path, "😂 Đã giữ Bài đăng chính ở Số 1 và xếp các bình luận NGẮN GỌN HÀI HƯỚC NHẤT ngay phía sau!"

def move_selected_comment_to_first(selected_row_idx, table_data, keep_main_post_first=True):
    rows = table_data.values.tolist() if hasattr(table_data, "values") else (table_data or [])
    r_idx = int(selected_row_idx or 0)
    if not rows or r_idx <= 0 or r_idx >= len(rows):
        return rows, 0, "💡 Mục này đã ở vị trí đầu rồi!"

    target_row = rows.pop(r_idx)
    # Nếu đang bật giữ Bài đăng chính ở Số 1, đưa bình luận được chọn lên vị trí Số 2 (ngay dưới Bài đăng chính)
    if keep_main_post_first and len(rows) > 0 and "Bài đăng" in str(rows[0][2]):
        rows.insert(1, target_row)
        rows = reindex_table_rows(rows)
        return rows, 1, f"⬆️ Đã đưa bình luận của @{target_row[3]} lên đầu danh sách bình luận (Ngay sau Bài đăng chính)!"
    else:
        rows.insert(0, target_row)
        rows = reindex_table_rows(rows)
        return rows, 0, f"⬆️ Đã đưa @{target_row[3]} lên Vị trí Số 1!"

def move_selected_comment_up(selected_row_idx, table_data):
    rows = table_data.values.tolist() if hasattr(table_data, "values") else (table_data or [])
    r_idx = int(selected_row_idx or 0)
    if not rows or r_idx <= 0 or r_idx >= len(rows):
        return rows, 0, "💡 Đã ở vị trí trên cùng!"

    rows[r_idx - 1], rows[r_idx] = rows[r_idx], rows[r_idx - 1]
    rows = reindex_table_rows(rows)
    return rows, r_idx - 1, f"🔼 Đã dịch @{rows[r_idx - 1][3]} lên vị trí Số {r_idx}!"

def move_selected_comment_down(selected_row_idx, table_data):
    rows = table_data.values.tolist() if hasattr(table_data, "values") else (table_data or [])
    r_idx = int(selected_row_idx or 0)
    if not rows or r_idx < 0 or r_idx >= len(rows) - 1:
        return rows, max(0, len(rows) - 1), "💡 Đã ở vị trí cuối cùng!"

    rows[r_idx + 1], rows[r_idx] = rows[r_idx], rows[r_idx + 1]
    rows = reindex_table_rows(rows)
    return rows, r_idx + 1, f"🔽 Đã dịch @{rows[r_idx + 1][3]} xuống vị trí Số {r_idx + 2}!"

async def on_table_row_clicked(table_data, fp_name, fp_logo, embed_wm, evt: gr.SelectData):
    try:
        row_idx = evt.index[0] if isinstance(evt.index, (list, tuple)) else int(evt.index)
        rows = table_data.values.tolist() if hasattr(table_data, "values") else (table_data or [])
        row = rows[row_idx]

        order_num = row[0] if len(row) > 0 else (row_idx + 1)
        username = str(row[3]) if len(row) > 3 else "le.nuageclair_"
        comment_text = str(row[4]) if len(row) > 4 else ""
        likes_val = str(row[5]) if len(row) > 5 else "52"

        key = get_item_key(username, comment_text)
        meta = EXTRACTED_META.get(key, {})
        custom_cfg = ITEM_CUSTOM_MEMES.get(key, {})
        media_to_use = custom_cfg.get("in_card_img") or meta.get("media_url", "")
        post_preset = custom_cfg.get("post_preset", row[7] if len(row) > 7 else "Không gắn")

        card_path = await render_single_threads_card_playwright(
            username=username,
            content_text=comment_text,
            time_str=meta.get("time", "5 ngày"),
            likes_str=likes_val,
            shares_str="1",
            avatar_src=meta.get("avatar_url", ""),
            media_src=media_to_use,
            author_avatar_src=meta.get("author_avatar_url", ""),
            fanpage_name=fp_name,
            fanpage_logo_src=fp_logo,
            embed_watermark_in_card=embed_wm,
            card_idx=row_idx
        )
        info_str = f"🎯 Đang chọn Vị trí #{order_num} ({row[2]} - @{username} - ❤️ {likes_val} tim)"
        return row_idx, card_path, info_str, post_preset
    except Exception as e:
        return 0, None, f"Lỗi hiển thị: {str(e)}", "Không gắn"

async def save_meme_for_selected_comment(
    selected_row_idx,
    table_data,
    in_card_meme_file,
    post_meme_preset,
    post_meme_custom_file,
    fp_name,
    fp_logo,
    embed_wm
):
    try:
        r_idx = int(selected_row_idx or 0)
        rows = table_data.values.tolist() if hasattr(table_data, "values") else (table_data or [])
        if r_idx < 0 or r_idx >= len(rows):
            r_idx = 0

        username = str(rows[r_idx][3])
        comment_text = str(rows[r_idx][4])
        likes_val = str(rows[r_idx][5]) if len(rows[r_idx]) > 5 else "52"
        key = get_item_key(username, comment_text)

        cfg = ITEM_CUSTOM_MEMES.get(key, {})
        if in_card_meme_file:
            cfg["in_card_img"] = in_card_meme_file
            rows[r_idx][6] = os.path.basename(str(in_card_meme_file))

        if post_meme_custom_file:
            cfg["post_custom_file"] = post_meme_custom_file
            cfg["post_preset"] = f"File: {os.path.basename(str(post_meme_custom_file))}"
            rows[r_idx][7] = cfg["post_preset"]
        else:
            cfg["post_custom_file"] = None
            cfg["post_preset"] = str(post_meme_preset)
            rows[r_idx][7] = str(post_meme_preset)

        ITEM_CUSTOM_MEMES[key] = cfg

        meta = EXTRACTED_META.get(key, {})
        media_to_use = cfg.get("in_card_img") or meta.get("media_url", "")

        card_path = await render_single_threads_card_playwright(
            username=username,
            content_text=comment_text,
            time_str=meta.get("time", "5 ngày"),
            likes_str=likes_val,
            shares_str="1",
            avatar_src=meta.get("avatar_url", ""),
            media_src=media_to_use,
            author_avatar_src=meta.get("author_avatar_url", ""),
            fanpage_name=fp_name,
            fanpage_logo_src=fp_logo,
            embed_watermark_in_card=embed_wm,
            card_idx=r_idx
        )
        msg = f"✅ Đã gắn Meme cho @{username}: Trong thẻ [{rows[r_idx][6]}] | Sau khi đọc [{rows[r_idx][7]}]"
        return rows, card_path, msg
    except Exception as e:
        return table_data, None, f"❌ Lỗi lưu Meme: {str(e)}"

async def clear_meme_for_selected_comment(selected_row_idx, table_data, fp_name, fp_logo, embed_wm):
    r_idx = int(selected_row_idx or 0)
    rows = table_data.values.tolist() if hasattr(table_data, "values") else (table_data or [])
    if 0 <= r_idx < len(rows):
        username = str(rows[r_idx][3])
        comment_text = str(rows[r_idx][4])
        likes_val = str(rows[r_idx][5]) if len(rows[r_idx]) > 5 else "52"
        key = get_item_key(username, comment_text)
        ITEM_CUSTOM_MEMES.pop(key, None)
        rows[r_idx][6] = "Trống"
        rows[r_idx][7] = "Không gắn"
        meta = EXTRACTED_META.get(key, {})
        card_path = await render_single_threads_card_playwright(
            username=username,
            content_text=comment_text,
            time_str=meta.get("time", "5 ngày"),
            likes_str=likes_val,
            avatar_src=meta.get("avatar_url", ""),
            media_src="",
            author_avatar_src=meta.get("author_avatar_url", ""),
            fanpage_name=fp_name,
            fanpage_logo_src=fp_logo,
            embed_watermark_in_card=embed_wm,
            card_idx=r_idx
        )
        return rows, card_path, f"🗑️ Đã xóa Meme của @{username}"
    return table_data, None, "Đã xóa Meme."

# ==============================================================================
# 8. PIPELINE TURBO V11.5: LUÔN ĐƯA BÀI ĐĂNG CHÍNH LÊN ĐẦU -> VIDEO GỐC -> CÁC CMT
# ==============================================================================

def create_sfx_pop(out_wav):
    subprocess.run([
        FFMPEG_EXE, "-y", "-f", "lavfi", "-i", "sine=frequency=580:duration=0.06",
        "-af", "afade=t=in:st=0:d=0.01,afade=t=out:st=0.02:d=0.04,volume=0.28",
        "-ar", "44100", "-ac", "2", out_wav
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return out_wav

async def export_threads_video_v115_turbo(
    table_data,
    post_video_player_file,
    bg_video_file,
    post_video_usage_mode,
    max_post_vid_seconds,
    block_shopping_links,
    keep_main_post_first,
    voice_mode,
    fp_name,
    fp_slogan,
    fp_logo,
    fp_pos,
    embed_wm_in_card,
    progress=gr.Progress()
):
    try:
        t_start = time.time()
        rows = table_data.values.tolist() if hasattr(table_data, "values") else (table_data or [])
        selected_rows = []
        skipped_spam_export = 0

        for r_idx, r in enumerate(rows):
            if len(r) >= 5:
                try:
                    order_val = float(r[0])
                except Exception:
                    order_val = float(r_idx + 1)
                is_checked = str(r[1]).lower() in ["true", "1", "yes", "✓"]
                role_str = str(r[2]).strip()
                txt_str = str(r[4]).strip()

                if is_checked and txt_str:
                    if block_shopping_links and ("Bài đăng" not in role_str) and is_shopping_or_link_spam_comment(txt_str):
                        skipped_spam_export += 1
                        continue

                    # Nếu bật giữ Bài đăng chính ở đầu -> Gán priority = 0 cho Bài đăng chính, priority = 1 cho các bình luận
                    priority_group = 0 if (keep_main_post_first and "Bài đăng" in role_str) else 1

                    selected_rows.append({
                        "priority": priority_group,
                        "order": order_val,
                        "orig_idx": r_idx,
                        "role": role_str,
                        "user": str(r[3]).strip() or "threads_user",
                        "text": txt_str,
                        "likes": str(r[5]).strip() if len(r) > 5 else "52",
                        "table_post_meme": str(r[7]).strip() if len(r) > 7 else "Không gắn"
                    })

        if not selected_rows:
            return None, None, "❌ Bạn chưa tích chọn mục nào trong cột 'Chọn xuất'! Hãy tích [✓] vào các bình luận muốn giữ lại."

        # Sắp xếp đảm bảo Bài đăng chính (priority=0) LUÔN ĐỨNG ĐẦU TIÊN, sau đó mới đến các bình luận theo thứ tự đã chọn
        selected_rows.sort(key=lambda x: (x["priority"], x["order"], x["orig_idx"]))

        voices_pool = ["vi-VN-HoaiMyNeural", "vi-VN-NamMinhNeural"]
        if voice_mode == "Chỉ giọng Nữ (Hoài My)":
            voices_pool = ["vi-VN-HoaiMyNeural"]
        elif voice_mode == "Chỉ giọng Nam (Nam Minh)":
            voices_pool = ["vi-VN-NamMinhNeural"]

        watermark_png = create_fanpage_video_watermark_overlay(fp_name, fp_slogan, fp_logo, fp_pos)
        sfx_pop = os.path.join(TEMP_DIR, "sfx_pop.wav")
        create_sfx_pop(sfx_pop)

        active_post_video = None
        if post_video_player_file is not None:
            cand_pv = post_video_player_file if isinstance(post_video_player_file, str) else getattr(post_video_player_file, "name", "")
            if cand_pv and os.path.exists(cand_pv):
                active_post_video = cand_pv
        if not active_post_video and EXTRACTED_POST_VIDEO_PATH and os.path.exists(EXTRACTED_POST_VIDEO_PATH):
            active_post_video = EXTRACTED_POST_VIDEO_PATH

        bg_path = None
        if bg_video_file is not None:
            cand_bg = bg_video_file if isinstance(bg_video_file, str) else getattr(bg_video_file, "name", "")
            if cand_bg and os.path.exists(cand_bg):
                bg_path = cand_bg
        elif "Dùng làm Video nền" in str(post_video_usage_mode) and active_post_video:
            bg_path = active_post_video

        progress(0.12, desc=f"⚡ [Turbo] Đang tạo đồng thời {len(selected_rows)} giọng đọc AI...")
        sem = asyncio.Semaphore(5)
        tts_tasks = []
        voice_mp3_paths = []
        for idx, item in enumerate(selected_rows):
            v_mp3 = os.path.join(TEMP_DIR, f"turbo_voice_{idx}.mp3")
            voice_mp3_paths.append(v_mp3)
            v_choice = voices_pool[idx % len(voices_pool)]
            tts_tasks.append(generate_comment_voice_synced(item["text"], v_mp3, voice_name=v_choice, sem=sem))
        await asyncio.gather(*tts_tasks)

        progress(0.32, desc=f"⚡ [Turbo] Đang chụp hàng loạt {len(selected_rows)} thẻ bình luận Ultra-HD...")
        batch_kwargs = []
        for idx, item in enumerate(selected_rows):
            key = get_item_key(item["user"], item["text"])
            meta = EXTRACTED_META.get(key, {})
            custom_cfg = ITEM_CUSTOM_MEMES.get(key, {})
            media_to_use = custom_cfg.get("in_card_img") or meta.get("media_url", "")
            batch_kwargs.append({
                "username": item["user"],
                "content_text": item["text"],
                "time_str": meta.get("time", "Bài gốc" if "Bài đăng" in item["role"] else f"{(idx % 5) + 1} ngày"),
                "likes_str": item["likes"],
                "shares_str": "1",
                "avatar_src": meta.get("avatar_url", ""),
                "media_src": media_to_use,
                "author_avatar_src": meta.get("author_avatar_url", ""),
                "fanpage_name": fp_name,
                "fanpage_logo_src": fp_logo,
                "embed_watermark_in_card": embed_wm_in_card,
                "card_idx": idx
            })
        card_png_paths = await render_batch_threads_cards_playwright(batch_kwargs)

        fps = 30
        segment_videos = []
        running_bg_time = 0.0
        bg_total_dur = max(5.0, get_exact_audio_duration(bg_path)) if bg_path else 60.0
        played_post_video_already = False

        for idx, item in enumerate(selected_rows):
            progress(0.45 + 0.45 * (idx / len(selected_rows)), desc=f"⚡ [Turbo] Đang kết xuất mục #{idx + 1}/{len(selected_rows)} ({item['role']} - @{item['user']})...")

            card_png = card_png_paths[idx]
            voice_mp3 = voice_mp3_paths[idx]

            cmt_wav = os.path.join(TEMP_DIR, f"cmt_synced_{idx}.wav")
            subprocess.run([
                FFMPEG_EXE, "-y", "-threads", "0",
                "-i", sfx_pop, "-i", voice_mp3,
                "-filter_complex", "[0:a][1:a]concat=n=2:v=0:a=1[aout]",
                "-map", "[aout]", "-ar", "44100", "-ac", "2", cmt_wav
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

            exact_dur = max(1.3, get_exact_audio_duration(cmt_wav))
            exact_frames = max(39, int(round(exact_dur * fps)))
            locked_dur = exact_frames / float(fps)

            seg_mp4 = os.path.join(TEMP_DIR, f"cmt_seg_{idx}.mp4")
            current_seg_bg = bg_path if bg_path else active_post_video

            if current_seg_bg:
                cur_bg_total = max(5.0, get_exact_audio_duration(current_seg_bg))
                start_offset = running_bg_time % max(1.0, cur_bg_total - locked_dur - 0.5) if cur_bg_total > locked_dur + 1 else 0.0
                running_bg_time += locked_dur
                vf = (
                    f"[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps={fps}[bg];"
                    f"[1:v]scale=960:-1[card];"
                    f"[bg][card]overlay=x='(W-w)/2':y='(H-h)/2':format=auto[tmp];"
                    f"[2:v]scale=1080:1920[wm];"
                    f"[tmp][wm]overlay=0:0[v]"
                )
                cmd = [
                    FFMPEG_EXE, "-y", "-threads", "0",
                    "-stream_loop", "-1", "-ss", f"{start_offset:.3f}", "-i", current_seg_bg,
                    "-loop", "1", "-framerate", str(fps), "-i", card_png,
                    "-loop", "1", "-framerate", str(fps), "-i", watermark_png,
                    "-i", cmt_wav,
                    "-filter_complex", vf,
                    "-map", "[v]", "-map", "3:a",
                    "-frames:v", str(exact_frames), "-t", f"{locked_dur:.3f}", "-r", str(fps),
                    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
                    seg_mp4
                ]
            else:
                vf = (
                    f"color=c=#0f172a:s=1080x1920:r={fps},drawgrid=w=120:h=120:t=2:c=#1e293b@0.8[bg];"
                    f"[0:v]scale=960:-1[card];"
                    f"[bg][card]overlay=x='(W-w)/2':y='(H-h)/2':format=auto[tmp];"
                    f"[1:v]scale=1080:1920[wm];"
                    f"[tmp][wm]overlay=0:0[v]"
                )
                cmd = [
                    FFMPEG_EXE, "-y", "-threads", "0",
                    "-loop", "1", "-framerate", str(fps), "-i", card_png,
                    "-loop", "1", "-framerate", str(fps), "-i", watermark_png,
                    "-i", cmt_wav,
                    "-filter_complex", vf,
                    "-map", "[v]", "-map", "2:a",
                    "-frames:v", str(exact_frames), "-t", f"{locked_dur:.3f}", "-r", str(fps),
                    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
                    seg_mp4
                ]

            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
            segment_videos.append(seg_mp4)

            is_main_post_row = ("Bài đăng" in item["role"]) or (idx == 0)
            if (
                active_post_video
                and not played_post_video_already
                and "Đọc Caption bài viết rồi phát Video gốc" in str(post_video_usage_mode)
                and is_main_post_row
            ):
                progress(0.55, desc="🎥 Đang chèn Video gốc của bài viết Threads ngay sau khi đọc xong Bài đăng chính...")
                post_vid_clip = render_post_original_video_clip(
                    active_post_video, watermark_png, max_dur=float(max_post_vid_seconds or 15), fps=fps
                )
                if post_vid_clip and os.path.exists(post_vid_clip):
                    segment_videos.append(post_vid_clip)
                    played_post_video_already = True

            key = get_item_key(item["user"], item["text"])
            custom_cfg = ITEM_CUSTOM_MEMES.get(key, {})
            post_preset_choice = custom_cfg.get("post_preset", item["table_post_meme"])
            post_custom_file = custom_cfg.get("post_custom_file")
            if (post_custom_file and os.path.exists(str(post_custom_file))) or (post_preset_choice and post_preset_choice != "Không gắn"):
                meme_offset = running_bg_time % max(1.0, bg_total_dur - 3.0) if bg_total_dur > 4.0 else 0.0
                meme_clip_path, m_dur = render_post_comment_meme_clip(
                    post_preset_choice, post_custom_file, current_seg_bg, meme_offset, watermark_png, idx, fps=fps
                )
                if meme_clip_path and os.path.exists(meme_clip_path):
                    segment_videos.append(meme_clip_path)
                    running_bg_time += m_dur

        progress(0.94, desc="⚡ [Turbo] Đang đóng gói MP4 siêu tốc (Stream Copy)...")
        concat_list = os.path.join(TEMP_DIR, "threads_sync_concat.txt")
        with open(concat_list, "w", encoding="utf-8") as f:
            for sv in segment_videos:
                f.write(f"file '{os.path.abspath(sv).replace(chr(92), '/')}'\n")

        ts = int(time.time())
        final_mp4 = os.path.join(OUTPUT_DIR, f"Threads_V115_PinnedPost_{ts}.mp4")
        res = subprocess.run([
            FFMPEG_EXE, "-y", "-f", "concat", "-safe", "0", "-i", concat_list,
            "-c", "copy", final_mp4
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        if res.returncode != 0 or not os.path.exists(final_mp4):
            subprocess.run([
                FFMPEG_EXE, "-y", "-threads", "0", "-f", "concat", "-safe", "0", "-i", concat_list,
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
                final_mp4
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

        elapsed = time.time() - t_start
        progress(1.0, desc="Hoàn tất 100%!")
        vid_note = " + Đã phát Video gốc sau Bài đăng chính" if played_post_video_already else ""
        return final_mp4, [final_mp4], f"⚡ HOÀN TẤT TRONG {elapsed:.1f} GIÂY (Bài đăng chính @{selected_rows[0]['user']} mở đầu + {len(selected_rows)-1} bình luận{vid_note})! Lưu tại: {final_mp4}"

    except Exception as e:
        return None, None, f"❌ Chi tiết lỗi: {str(e)}"

# ==============================================================================
# GIAO DIỆN CHÍNH: THREADS STUDIO V11.5 PIN MAIN POST FIRST
# ==============================================================================

CUSTOM_CSS_TOOL2 = """
.gradio-container {
    background: linear-gradient(135deg, #0f172a 0%, #2e1065 50%, #3b0764 100%) !important;
    font-family: 'Segoe UI', Inter, sans-serif !important;
}
.threads-banner {
    background: linear-gradient(90deg, #6366f1, #ec4899, #f43f5e);
    padding: 22px 28px;
    border-radius: 18px;
    color: white !important;
    box-shadow: 0 10px 28px rgba(236, 72, 153, 0.35);
    margin-bottom: 18px;
}
.threads-banner h1 { color: #ffffff !important; margin: 0 0 6px 0 !important; font-size: 25px !important; }
.threads-banner p { color: #fce7f3 !important; margin: 0 !important; font-size: 15px !important; }
button.primary {
    background: linear-gradient(90deg, #ec4899 0%, #6366f1 100%) !important;
    border: none !important;
    color: white !important;
    font-weight: 700 !important;
    font-size: 15px !important;
    padding: 12px !important;
    border-radius: 12px !important;
}
"""

DEFAULT_THREADS_DATA = [
    [1, True, "Bài đăng chính", "chuyen_kham_nvqs", "Sau này ai đi khám nghĩa vụ quân sự thì đừng lo cái văn cận 3 độ thiếu quân vẫn đi nha. Năm ngoái tôi cận 4,25 độ đem giấy bệnh viện mắt theo mà ông khám nói cái văn y như trên...", 1420, "Trống", "Không gắn"],
    [2, True, "Bình luận #1", "le.nuageclair_", "tưởng đọc thiếu 😂", 52, "Trống", "Meme: Ảo thật đấy 🤔 (1.4s)"],
    [3, True, "Bình luận #2", "do0.27", "Mẹ đánh không đau bằng ngồi sau con gái 💀", 890, "Trống", "Meme: Cười xỉu 😂 (1.4s)"],
    [4, True, "Bình luận #3", "luat_su_tre", "Nên đọc thông tư 105 để biết phân loại sức khỏe, thông tư 68 để biết được tiêu chuẩn ra làm sao, có giấy khám bệnh gì cứ trình ra hết trong vòng 6 tháng.", 310, "Trống", "Meme: Chuẩn không cần chỉnh 👏 (1.4s)"],
]

custom_theme_2 = gr.themes.Soft(primary_hue="pink", secondary_hue="indigo", neutral_hue="slate")

with gr.Blocks(title="Tool 2: Threads Studio V11.5 - Pin Main Post First", theme=custom_theme_2, css=CUSTOM_CSS_TOOL2) as demo2:
    selected_row_state = gr.State(0)

    gr.HTML(
        """
        <div class="threads-banner">
            <h1>📌 TOOL 2: THREADS STUDIO V11.5 (GHIM BÀI VIẾT CHÍNH LÊN ĐẦU + CÁC CMT THEO SAU)</h1>
            <p>Tự động định vị đúng Bài viết chính từ link liên kết để đưa lên Vị trí Số 1, tiếp theo là danh sách các bình luận sâu ở đoạn giữa trong bài viết đó</p>
        </div>
        """
    )

    with gr.Row():
        # CỘT TRÁI
        with gr.Column(scale=6):
            with gr.Group():
                gr.Markdown("### 🛡️ Bước 1: Đánh Dấu Bản Quyền Sở Hữu Fanpage / Kênh")
                with gr.Row():
                    fp_name_in = gr.Textbox(
                        value="Bún Đá Rau Má",
                        placeholder="Nhập tên Fanpage / Kênh TikTok của bạn...",
                        label="Tên Fanpage / Chủ sở hữu",
                        scale=3
                    )
                    fp_slogan_in = gr.Textbox(
                        value="Follow Fanpage để xem thêm bình luận hài hước!",
                        label="Dòng Slogan phụ trên huy hiệu Fanpage",
                        scale=3
                    )
                with gr.Row():
                    fp_logo_in = gr.Image(
                        type="filepath",
                        label="Logo / Avatar Fanpage (Tùy chọn)",
                        height=95,
                        scale=2
                    )
                    with gr.Column(scale=4):
                        fp_pos_in = gr.Radio(
                            choices=[
                                "Đóng dấu Huy hiệu Fanpage ở Phía Trên Video",
                                "Đóng dấu Huy hiệu Fanpage ở Phía Dưới Video",
                                "Không đóng dấu trên nền Video (Chỉ đóng dấu trong thẻ Cmt)"
                            ],
                            value="Đóng dấu Huy hiệu Fanpage ở Phía Trên Video",
                            label="Vị trí Huy hiệu Fanpage trên Video"
                        )
                        embed_wm_checkbox = gr.Checkbox(
                            value=True,
                            label="Đóng dấu tên Fanpage trực tiếp vào trong Thẻ Bình Luận & Ảnh Meme"
                        )

            with gr.Group():
                gr.Markdown("### 🔗 Bước 2: Dán Link Bài Viết (Bài Viết Chính Luôn Đứng Đầu Tiên, Sau Đó Là Các Cmt)")
                with gr.Row():
                    threads_url_in = gr.Textbox(
                        placeholder="Dán link bài viết Threads vào đây (Bài viết chính của link sẽ luôn đứng ở Số 1)...",
                        label="Đường link bài viết Threads đã sao chép",
                        scale=4
                    )
                    btn_fetch_threads = gr.Button("📸 QUÉT BÀI CHÍNH & CMT", variant="primary", scale=2)

                with gr.Row():
                    scroll_depth_slider = gr.Slider(
                        minimum=3, maximum=20, value=10, step=1,
                        label="🔄 Độ sâu cuộn trang lấy bình luận (Lấy nhiều cmt ở đoạn giữa & dưới)"
                    )
                    auto_check_limit_slider = gr.Slider(
                        minimum=3, maximum=40, value=8, step=1,
                        label="✅ Số mục tự động tích chọn sẵn (Tính từ Bài đăng chính ở Số 1 trở xuống)"
                    )

                section_focus_radio = gr.Radio(
                    choices=[
                        "Ưu tiên Đoạn Giữa (Bài đăng chính ở Số 1 -> Tiếp theo là cụm cmt ở khúc giữa bài viết)",
                        "Chỉ lấy từ Đoạn Giữa trở đi (Bài đăng chính ở Số 1 -> Tiếp theo là cmt từ giữa về cuối)",
                        "Giữ nguyên thứ tự từ trên xuống dưới (Bài đăng chính ở Số 1 -> Cmt từ đầu đến cuối)"
                    ],
                    value="Ưu tiên Đoạn Giữa (Bài đăng chính ở Số 1 -> Tiếp theo là cụm cmt ở khúc giữa bài viết)",
                    label="🎯 Thứ tự sắp xếp các Bình luận sau Bài đăng chính"
                )

                block_shopping_chk = gr.Checkbox(
                    value=True,
                    label="🚫 Tự động chặn & loại bỏ tất cả bình luận gắn link giỏ hàng (Shopee, TikTok Shop, Lazada, link bio...)"
                )

                with gr.Row():
                    extracted_post_video_player = gr.Video(
                        label="🎥 Video Gốc Của Bài Viết Trên Threads (Tự động tải về nếu bài viết có video)",
                        height=200,
                        interactive=True,
                        scale=3
                    )
                    with gr.Column(scale=3):
                        post_video_usage_radio = gr.Radio(
                            choices=[
                                "Đọc Caption bài viết rồi phát Video gốc (Có tiếng gốc), sau đó đọc các Bình luận",
                                "Dùng làm Video nền 9:16 phía sau các bình luận",
                                "Chỉ xem trên Tool (Không ghép vào video xuất ra)"
                            ],
                            value="Đọc Caption bài viết rồi phát Video gốc (Có tiếng gốc), sau đó đọc các Bình luận",
                            label="🎬 Kịch bản phát Video gốc của bài viết"
                        )
                        max_post_vid_sec_slider = gr.Slider(
                            minimum=3, maximum=45, value=15, step=1,
                            label="⏱️ Số giây tối đa phát Video gốc bài viết"
                        )
                        raw_paste_in = gr.Textbox(
                            lines=2,
                            placeholder="Hoặc dán nhanh nhiều bình luận vào đây...",
                            label="Dán nhanh bình luận (Tùy chọn)"
                        )

            fetch_status = gr.Textbox(
                label="📢 Trạng thái",
                value="💡 Đã khóa chế độ: Bài viết chính của đường link luôn đứng ở Vị trí Số 1, tiếp theo sau là các bình luận trong bài viết đó!",
                interactive=False
            )

            with gr.Group():
                gr.Markdown("### 📋 Bước 3: Lựa Chọn Bình Luận Nên Giữ `[✓]` Hoặc Bỏ Đi `[ ]`")
                keep_main_post_chk = gr.Checkbox(
                    value=True,
                    label="📌 Luôn khóa cố định 'Bài đăng chính' ở Vị trí Số 1 trên cùng (Các bình luận luôn nằm từ Số 2 trở đi)"
                )
                with gr.Row():
                    btn_focus_mid = gr.Button("🎯 ĐƯA CMT ĐOẠN GIỮA LÊN SAU BÀI CHÍNH", variant="primary", scale=2)
                    btn_sort_likes = gr.Button("❤️ XẾP CMT NHIỀU TIM NHẤT", variant="primary", scale=2)
                    btn_sort_funny = gr.Button("😂 XẾP CMT NGẮN GỌN HÀI HƯỚC", variant="primary", scale=2)

                with gr.Row():
                    btn_check_topN = gr.Button("✅ Chỉ tích chọn N dòng đầu", scale=2)
                    btn_uncheck_all = gr.Button("⬜ Bỏ tích các Cmt (Giữ Bài chính)", scale=2)
                    btn_check_all = gr.Button("☑️ Tích chọn tất cả", scale=1)
                    btn_delete_unchecked = gr.Button("🗑️ Xóa các dòng không tích", scale=2)

                with gr.Row():
                    btn_move_first = gr.Button("⬆️ Đưa Cmt đang chọn lên đầu Cmt", scale=2)
                    btn_move_up = gr.Button("🔼 Dịch lên 1 bậc", scale=1)
                    btn_move_down = gr.Button("🔽 Dịch xuống 1 bậc", scale=1)
                    btn_clean_spam = gr.Button("🛡️ Lọc cmt giỏ hàng", scale=1)

                comments_table = gr.Dataframe(
                    headers=["Thứ tự", "Chọn xuất", "Phân loại", "Tên tài khoản", "Nội dung bình luận", "❤️ Lượt tim", "Ảnh Meme trong thẻ", "Meme phát SAU khi đọc"],
                    datatype=["number", "bool", "str", "str", "str", "number", "str", "str"],
                    value=DEFAULT_THREADS_DATA,
                    interactive=True,
                    wrap=True,
                    label="Danh sách Bài đăng chính (Số 1) & các Bình luận trong bài viết"
                )

        # CỘT PHẢI
        with gr.Column(scale=5):
            selected_card_info = gr.Textbox(
                label="🎯 Mục đang chọn",
                value="Đang chọn Vị trí #1 (Bài đăng chính - @chuyen_kham_nvqs)",
                interactive=False
            )
            card_preview_img = gr.Image(
                label="🖼️ Xem Trước Thẻ Bài Viết / Bình Luận",
                type="filepath",
                interactive=False
            )

            with gr.Group():
                gr.Markdown("### 🎭 Bước 4: Điều Chỉnh Meme Cho Mục Đang Chọn")
                in_card_meme_up = gr.Image(
                    type="filepath",
                    label="1. Ảnh Meme nằm TRONG thẻ bình luận này",
                    height=115
                )
                post_meme_preset_dd = gr.Dropdown(
                    choices=list(BUILTIN_MEME_PRESETS.keys()),
                    value="Meme: Ảo thật đấy 🤔 (1.4s)",
                    label="2A. Chọn Meme phản ứng phát NGAY SAU KHI ĐỌC XONG mục này"
                )
                post_meme_file_up = gr.File(
                    file_types=[".mp4", ".mov", ".gif", ".png", ".jpg", ".jpeg"],
                    type="filepath",
                    label="2B. Hoặc tải lên Video Meme (.mp4) / Ảnh Meme riêng để phát sau mục này"
                )
                with gr.Row():
                    btn_save_meme = gr.Button("💾 LƯU MEME CHO MỤC ĐANG CHỌN", variant="primary", scale=3)
                    btn_clear_meme = gr.Button("🗑️ Xóa Meme", scale=1)

            with gr.Group():
                gr.Markdown("### ⚡ Bước 5: Xuất Video Siêu Tốc (Bài Chính Đứng Đầu -> Cmt Theo Sau)")
                bg_parkour_in = gr.Video(label="Tải lên Video Nền 9:16 (Minecraft Parkour... hoặc để trống dùng Video gốc bài viết)")
                voice_threads_in = gr.Radio(
                    choices=[
                        "Đổi giọng Nam & Nữ luân phiên theo từng bình luận",
                        "Chỉ giọng Nữ (Hoài My)",
                        "Chỉ giọng Nam (Nam Minh)"
                    ],
                    value="Đổi giọng Nam & Nữ luân phiên theo từng bình luận",
                    label="🎙️ Chế độ Giọng đọc"
                )
                btn_export_threads = gr.Button("⚡ XUẤT VIDEO SIÊU TỐC (BÀI ĐĂNG CHÍNH -> VIDEO GỐC -> CÁC CMT)", variant="primary")

            threads_vid_out = gr.Video(label="📺 Xem trước Video Threads Hoàn Chỉnh (9:16)")
            threads_file_out = gr.File(label="📥 Tải Video Threads MP4")

    demo2.load(
        fn=lambda tbl, fpn, fpl, emb: render_single_threads_card_playwright(
            username=tbl[0][3], content_text=tbl[0][4], likes_str=str(tbl[0][5]), fanpage_name=fpn, fanpage_logo_src=fpl or "", embed_watermark_in_card=emb, card_idx=0
        ),
        inputs=[comments_table, fp_name_in, fp_logo_in, embed_wm_checkbox],
        outputs=[card_preview_img]
    )

    btn_fetch_threads.click(
        fn=extract_real_threads_comments_and_video,
        inputs=[
            threads_url_in, raw_paste_in, block_shopping_chk,
            scroll_depth_slider, section_focus_radio, auto_check_limit_slider,
            fp_name_in, fp_logo_in, embed_wm_checkbox
        ],
        outputs=[comments_table, card_preview_img, extracted_post_video_player, fetch_status]
    )

    comments_table.select(
        fn=on_table_row_clicked,
        inputs=[comments_table, fp_name_in, fp_logo_in, embed_wm_checkbox],
        outputs=[selected_row_state, card_preview_img, selected_card_info, post_meme_preset_dd]
    )

    btn_focus_mid.click(
        fn=focus_middle_comments_on_current_table,
        inputs=[comments_table],
        outputs=[comments_table, fetch_status]
    )

    btn_sort_likes.click(
        fn=sort_comments_by_most_likes,
        inputs=[comments_table, keep_main_post_chk, fp_name_in, fp_logo_in, embed_wm_checkbox],
        outputs=[comments_table, selected_row_state, card_preview_img, fetch_status]
    )

    btn_sort_funny.click(
        fn=sort_comments_by_short_and_funny,
        inputs=[comments_table, keep_main_post_chk, fp_name_in, fp_logo_in, embed_wm_checkbox],
        outputs=[comments_table, selected_row_state, card_preview_img, fetch_status]
    )

    btn_check_topN.click(
        fn=bulk_select_top_n_comments,
        inputs=[comments_table, auto_check_limit_slider],
        outputs=[comments_table, fetch_status]
    )

    btn_uncheck_all.click(
        fn=lambda tbl: bulk_toggle_all_comments(tbl, False),
        inputs=[comments_table],
        outputs=[comments_table, fetch_status]
    )

    btn_check_all.click(
        fn=lambda tbl: bulk_toggle_all_comments(tbl, True),
        inputs=[comments_table],
        outputs=[comments_table, fetch_status]
    )

    btn_delete_unchecked.click(
        fn=delete_unchecked_comments,
        inputs=[comments_table],
        outputs=[comments_table, fetch_status]
    )

    btn_clean_spam.click(
        fn=remove_shopping_links_from_current_table,
        inputs=[comments_table],
        outputs=[comments_table, fetch_status]
    )

    btn_move_first.click(
        fn=move_selected_comment_to_first,
        inputs=[selected_row_state, comments_table, keep_main_post_chk],
        outputs=[comments_table, selected_row_state, fetch_status]
    )

    btn_move_up.click(
        fn=move_selected_comment_up,
        inputs=[selected_row_state, comments_table],
        outputs=[comments_table, selected_row_state, fetch_status]
    )

    btn_move_down.click(
        fn=move_selected_comment_down,
        inputs=[selected_row_state, comments_table],
        outputs=[comments_table, selected_row_state, fetch_status]
    )

    btn_save_meme.click(
        fn=save_meme_for_selected_comment,
        inputs=[
            selected_row_state, comments_table, in_card_meme_up,
            post_meme_preset_dd, post_meme_file_up, fp_name_in, fp_logo_in, embed_wm_checkbox
        ],
        outputs=[comments_table, card_preview_img, fetch_status]
    )

    btn_clear_meme.click(
        fn=clear_meme_for_selected_comment,
        inputs=[selected_row_state, comments_table, fp_name_in, fp_logo_in, embed_wm_checkbox],
        outputs=[comments_table, card_preview_img, fetch_status]
    )

    btn_export_threads.click(
        fn=export_threads_video_v115_turbo,
        inputs=[
            comments_table, extracted_post_video_player, bg_parkour_in,
            post_video_usage_radio, max_post_vid_sec_slider, block_shopping_chk, keep_main_post_chk, voice_threads_in,
            fp_name_in, fp_slogan_in, fp_logo_in, fp_pos_in, embed_wm_checkbox
        ],
        outputs=[threads_vid_out, threads_file_out, fetch_status]
    )

if __name__ == "__main__":
    demo2.launch(server_port=7861, inbrowser=True)