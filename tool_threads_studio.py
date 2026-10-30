import os
import re
import json
import time
import shutil
import base64
import asyncio
import subprocess
import requests
import gradio as gr
from bs4 import BeautifulSoup
import edge_tts
from gtts import gTTS
from PIL import Image

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
OUTPUT_DIR = os.path.join(BASE_DIR, "VIDEO_THREADS_HOAN_CHINH")
TEMP_DIR = os.path.join(BASE_DIR, "temp_threads_ultrahd")
CARDS_DIR = os.path.join(TEMP_DIR, "hd_cards")

os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(TEMP_DIR, exist_ok=True)
os.makedirs(CARDS_DIR, exist_ok=True)

# Lưu trữ thông tin chi tiết từng bình luận quét được (kèm ảnh meme đính kèm & avatar thật)
EXTRACTED_META = {}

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

def get_exact_audio_duration(file_path):
    if not os.path.exists(file_path):
        return 0.0
    cmd = [FFMPEG_EXE, "-i", file_path]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="ignore")
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", proc.stderr)
    if m:
        return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    return 0.0

async def generate_comment_voice_synced(text, output_mp3, voice_name="vi-VN-HoaiMyNeural"):
    clean_txt = re.sub(r'[*_#~`>|\\/<>{}\[\]]+', ' ', str(text))
    clean_txt = re.sub(r'\s+', ' ', clean_txt).strip() or "Bình luận."
    raw_tmp = output_mp3 + "_raw.mp3"
    if os.path.exists(raw_tmp):
        try:
            os.remove(raw_tmp)
        except Exception:
            pass

    ok = False
    for _ in range(2):
        try:
            comm = edge_tts.Communicate(clean_txt[:1800], voice_name)
            await comm.save(raw_tmp)
            if os.path.exists(raw_tmp) and os.path.getsize(raw_tmp) > 600:
                ok = True
                break
        except Exception:
            await asyncio.sleep(0.3)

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
            "-af", "silenceremove=start_periods=1:start_silence=0.04:start_threshold=-45dB,apad=pad_dur=0.10",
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

# ==============================================================================
# BỘ CHỤP THẺ THREADS SIÊU NÉT 4K BẰNG CHROMIUM (GIỐNG HỆT ẢNH MẪU 100%)
# ==============================================================================

def image_file_to_data_uri(path_or_url):
    """Chuyển file ảnh hoặc URL ảnh thành base64 để hiển thị tức thì 100% không bao giờ lỗi tải ảnh"""
    if not path_or_url:
        return ""
    if str(path_or_url).startswith("data:image"):
        return path_or_url
    try:
        if os.path.exists(str(path_or_url)):
            with open(path_or_url, "rb") as f:
                b64 = base64.b64encode(f.read()).decode("utf-8")
            return f"data:image/jpeg;base64,{b64}"
        elif str(path_or_url).startswith("http"):
            r = requests.get(path_or_url, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
            if r.status_code == 200 and len(r.content) > 300:
                b64 = base64.b64encode(r.content).decode("utf-8")
                return f"data:image/jpeg;base64,{b64}"
    except Exception:
        pass
    return ""

async def render_ultrahd_threads_card_playwright(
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
    card_idx=0
):
    """
    Sử dụng Chromium ở chế độ Retina 4x (Ultra-HD) để chụp thẻ bình luận chuẩn giao diện Threads thật
    giống hệt 100% bức ảnh mẫu 'le.nuageclair_' của bạn:
    - Avatar tròn + nút dấu '+' đen viền trắng
    - Tên tài khoản đậm + thời gian màu xám ('5 ngày')
    - Góc trên phải: Avatar nhỏ của tác giả bài viết kèm trái tim đỏ + Logo Threads (@)
    - Nội dung chữ sắc nét + Hỗ trợ đầy đủ Emoji + Khung ảnh meme bo góc (nếu có)
    - Hàng dưới: 4 icon SVG chuẩn của Threads (Tim, Comment, Repost, Share)
    """
    from playwright.async_api import async_playwright

    av_uri = image_file_to_data_uri(avatar_src)
    media_uri = image_file_to_data_uri(media_src)
    author_av_uri = image_file_to_data_uri(author_avatar_src) or av_uri

    clean_user = str(username).strip().lstrip("@") or "threads_user"
    first_letter = clean_user[0].upper()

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

    media_html = (
        f'''
        <div class="media-container">
            <img src="{media_uri}" class="media-img" />
        </div>
        ''' if media_uri else ''
    )

    html_template = f"""
    <!DOCTYPE html>
    <html>
    <head>
    <meta charset="utf-8">
    <style>
        * {{
            box-sizing: border-box;
            margin: 0;
            padding: 0;
            -webkit-font-smoothing: antialiased;
        }}
        body {{
            background: transparent;
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
            padding: 12px;
            display: inline-block;
        }}
        .threads-card {{
            width: 620px;
            background: #ffffff;
            border-radius: 28px;
            padding: 22px 24px 20px 22px;
            box-shadow: 0 10px 30px rgba(0, 0, 0, 0.14);
            border: 1px solid rgba(0, 0, 0, 0.06);
            display: flex;
            flex-direction: row;
            gap: 15px;
            position: relative;
        }}
        .left-col {{
            display: flex;
            flex-direction: column;
            align-items: center;
            width: 54px;
            flex-shrink: 0;
        }}
        .avatar-wrapper {{
            position: relative;
            width: 52px;
            height: 52px;
        }}
        .avatar-img, .avatar-fallback {{
            width: 52px;
            height: 52px;
            border-radius: 50%;
            object-fit: cover;
            border: 1px solid rgba(0,0,0,0.08);
        }}
        .avatar-fallback {{
            background: linear-gradient(135deg, #6366f1, #ec4899);
            color: #fff;
            font-weight: 700;
            font-size: 23px;
            display: flex;
            align-items: center;
            justify-content: center;
        }}
        .plus-badge {{
            position: absolute;
            bottom: -2px;
            right: -2px;
            width: 21px;
            height: 21px;
            background: #000000;
            color: #ffffff;
            border-radius: 50%;
            border: 2.2px solid #ffffff;
            display: flex;
            align-items: center;
            justify-content: center;
            font-size: 15px;
            font-weight: 700;
            line-height: 1;
        }}
        .right-col {{
            flex: 1;
            min-width: 0;
        }}
        .header-row {{
            display: flex;
            align-items: center;
            justify-content: space-between;
            margin-bottom: 4px;
        }}
        .user-info {{
            display: flex;
            align-items: baseline;
            gap: 8px;
        }}
        .username {{
            font-size: 19px;
            font-weight: 700;
            color: #000000;
            letter-spacing: -0.2px;
        }}
        .timestamp {{
            font-size: 18px;
            font-weight: 400;
            color: #999999;
        }}
        .top-right-badges {{
            display: flex;
            align-items: center;
            gap: 12px;
        }}
        .author-liked {{
            position: relative;
            width: 26px;
            height: 26px;
        }}
        .mini-author-av {{
            width: 24px;
            height: 24px;
            border-radius: 50%;
            object-fit: cover;
        }}
        .mini-heart {{
            position: absolute;
            bottom: -3px;
            left: -6px;
            font-size: 12px;
            filter: drop-shadow(0 1px 1px rgba(0,0,0,0.2));
        }}
        .threads-logo {{
            width: 24px;
            height: 24px;
            color: #000000;
        }}
        .content-text {{
            font-size: 20px;
            line-height: 1.42;
            color: #0f0f0f;
            font-weight: 400;
            word-wrap: break-word;
            white-space: pre-wrap;
            margin-bottom: 12px;
        }}
        .media-container {{
            margin-top: 6px;
            margin-bottom: 14px;
            border-radius: 16px;
            overflow: hidden;
            border: 1px solid rgba(0, 0, 0, 0.08);
            background: #ffffff;
            max-height: 440px;
            display: flex;
            justify-content: center;
            align-items: center;
        }}
        .media-img {{
            width: 100%;
            max-height: 440px;
            object-fit: contain;
            display: block;
        }}
        .actions-row {{
            display: flex;
            align-items: center;
            gap: 26px;
            margin-top: 6px;
            color: #1c1c1e;
        }}
        .action-item {{
            display: flex;
            align-items: center;
            gap: 7px;
            font-size: 17px;
            font-weight: 450;
            color: #1c1c1e;
        }}
        .action-item svg {{
            width: 23px;
            height: 23px;
            stroke: #1c1c1e;
            stroke-width: 1.9;
            fill: none;
        }}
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
                        <!-- Logo Threads (@) chuẩn xác như hình mẫu -->
                        <svg class="threads-logo" viewBox="0 0 192 192" fill="currentColor">
                            <path d="M141.537 88.988a66.667 66.667 0 0 0-2.518-1.143c-1.482-27.307-16.403-42.94-41.457-43.1h-.34c-14.986 0-27.449 6.396-35.12 18.036l13.779 9.452c5.73-8.695 14.724-10.548 21.348-10.548h.229c8.249.053 14.474 2.452 18.503 7.13 2.932 3.405 4.893 8.111 5.864 14.05-7.314-1.243-15.224-1.626-23.68-1.14-23.82 1.372-39.134 15.265-38.105 34.569.522 9.792 5.4 18.216 13.735 23.719 7.047 4.652 16.124 6.927 25.557 6.412 12.458-.683 22.231-5.436 29.049-14.127 5.178-6.6 8.452-15.153 9.898-25.93 5.937 3.583 10.337 8.298 12.767 13.966 4.132 9.635 4.373 25.468-8.546 38.376-11.319 11.308-24.925 16.2-45.488 16.351-22.809-.169-40.06-7.484-51.275-21.742C35.236 139.966 29.808 120.682 29.605 96c.203-24.682 5.63-43.966 16.133-57.317C56.954 24.425 74.204 17.11 97.013 16.94c22.975.17 40.526 7.52 52.171 21.847 5.71 7.026 10.015 15.86 12.853 26.162l16.147-4.308c-3.44-12.68-8.853-23.606-16.219-32.668C147.036 9.607 125.202.195 97.07 0h-.113C68.882.195 47.292 9.643 32.788 28.08 19.882 44.485 13.224 67.315 13.001 95.932L13 96v.067c.224 28.617 6.882 51.447 19.788 67.854C47.292 182.358 68.882 191.806 96.957 192h.113c24.96-.173 42.554-6.708 57.048-21.19 18.963-18.945 18.392-42.692 12.142-57.27-4.484-10.454-13.033-18.945-24.723-24.552Zm-43.096 40.919c-10.44.588-21.286-4.098-21.82-14.135-.397-7.442 5.296-15.746 22.461-16.735 1.966-.113 3.895-.169 5.79-.169 6.235 0 12.068.604 17.371 1.765-1.978 24.702-13.58 28.713-23.802 29.274Z"/>
                        </svg>
                    </div>
                </div>

                <div class="content-text">{content_text}</div>

                {media_html}

                <div class="actions-row">
                    <!-- Heart -->
                    <div class="action-item">
                        <svg viewBox="0 0 24 24"><path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z" stroke-linejoin="round"/></svg>
                        <span>{likes_str}</span>
                    </div>
                    <!-- Comment -->
                    <div class="action-item">
                        <svg viewBox="0 0 24 24"><path d="M20.656 17.008a9.993 9.993 0 1 0-3.59 3.615L22 22Z" stroke-linejoin="round"/></svg>
                        <span>{replies_str}</span>
                    </div>
                    <!-- Repost -->
                    <div class="action-item">
                        <svg viewBox="0 0 24 24"><path d="M17 2l4 4-4 4"/><path d="M3 11v-1a4 4 0 0 1 4-4h14"/><path d="M7 22l-4-4 4-4"/><path d="M21 13v1a4 4 0 0 1-4 4H3"/></svg>
                        <span>{reposts_str}</span>
                    </div>
                    <!-- Share -->
                    <div class="action-item">
                        <svg viewBox="0 0 24 24"><line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2" stroke-linejoin="round"/></svg>
                        <span>{shares_str}</span>
                    </div>
                </div>
            </div>
        </div>
    </body>
    </html>
    """

    out_png = os.path.join(CARDS_DIR, f"hd_threads_card_{card_idx}_{int(time.time()*1000)%100000}.png")

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        # device_scale_factor=3 cho ảnh siêu nét (chiều ngang ~1900px, chữ & icon căng nét như chụp màn hình iPhone Pro Max)
        context = await browser.new_context(viewport={"width": 700, "height": 900}, device_scale_factor=3)
        page = await context.new_page()
        await page.set_content(html_template, wait_until="load")
        await page.wait_for_timeout(150)
        card_el = await page.query_selector("#card")
        await card_el.screenshot(path=out_png, omit_background=True)
        await browser.close()

    return out_png

# ==============================================================================
# QUÉT DỮ LIỆU THẬT TỪ LINK THREADS (LẤY CẢ AVATAR, CHỮ, SỐ TIM & ẢNH MEME TRONG CMT)
# ==============================================================================

def parse_threads_json_full(obj, collected):
    """Bóc tách đầy đủ: Username, Avatar thật, Nội dung chữ, Số tim và Ảnh meme đính kèm trong bình luận"""
    if isinstance(obj, dict):
        user_info = obj.get("user")
        caption_info = obj.get("caption")
        if isinstance(user_info, dict) and isinstance(caption_info, dict):
            uname = user_info.get("username")
            av_url = user_info.get("profile_pic_url") or ""
            ctext = caption_info.get("text") or ""
            like_count = obj.get("like_count")

            # Tìm ảnh meme đính kèm trong bình luận (image_versions2)
            media_url = ""
            img_vers = obj.get("image_versions2")
            if isinstance(img_vers, dict) and isinstance(img_vers.get("candidates"), list):
                cands = img_vers["candidates"]
                if cands and isinstance(cands[0], dict):
                    media_url = cands[0].get("url") or ""

            if uname and (ctext.strip() or media_url):
                collected.append({
                    "user": str(uname).strip(),
                    "text": str(ctext).strip(),
                    "avatar_url": str(av_url),
                    "media_url": str(media_url),
                    "likes": str(like_count) if like_count is not None else str((abs(hash(uname)) % 120) + 12)
                })
        for _, v in obj.items():
            parse_threads_json_full(v, collected)
    elif isinstance(obj, list):
        for item in obj:
            parse_threads_json_full(item, collected)

async def extract_real_threads_comments(url, raw_pasted_text):
    global EXTRACTED_META
    EXTRACTED_META.clear()

    extracted_items = []

    if url and url.strip().startswith("http"):
        clean_url = url.strip()
        try:
            from playwright.async_api import async_playwright
            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=True)
                context = await browser.new_context(
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
                    viewport={"width": 900, "height": 1200}
                )
                page = await context.new_page()
                await page.goto(clean_url, wait_until="networkidle", timeout=28000)
                await page.wait_for_timeout(1800)

                for _ in range(3):
                    await page.mouse.wheel(0, 950)
                    await page.wait_for_timeout(650)

                html_content = await page.content()
                soup = BeautifulSoup(html_content, "html.parser")
                for script_tag in soup.find_all("script", {"type": "application/json"}):
                    try:
                        data = json.loads(script_tag.string or "")
                        parse_threads_json_full(data, extracted_items)
                    except Exception:
                        pass

                # Dự phòng quét từ DOM nếu JSON bị thay đổi cấu trúc
                if not extracted_items:
                    containers = await page.query_selector_all('[data-pressable-container="true"]')
                    for c in containers:
                        inner = await c.inner_text()
                        lines = [l.strip() for l in inner.splitlines() if l.strip()]
                        if len(lines) >= 2:
                            u_cand = lines[0].split()[0]
                            body_lines = [
                                l for l in lines[1:]
                                if not re.match(r'^(\d+\s*(?:giờ|phút|ngày|tuần|h|m|d|w)|\d+\s*(?:lượt thích|likes?|trả lời))$', l.lower())
                                and not l.isdigit()
                            ]
                            imgs = await c.query_selector_all("img")
                            av_src = await imgs[0].get_attribute("src") if len(imgs) >= 1 else ""
                            media_src = await imgs[1].get_attribute("src") if len(imgs) >= 2 else ""
                            if body_lines or media_src:
                                extracted_items.append({
                                    "user": u_cand,
                                    "text": " ".join(body_lines),
                                    "avatar_url": av_src or "",
                                    "media_url": media_src or "",
                                    "likes": str((abs(hash(u_cand)) % 95) + 15)
                                })
                await browser.close()
        except Exception:
            pass

    if raw_pasted_text and raw_pasted_text.strip():
        blocks = [b.strip() for b in re.split(r'\n\s*\n|\n', raw_pasted_text.strip()) if b.strip()]
        for idx, b in enumerate(blocks):
            if ":" in b and len(b.split(":")[0]) < 30:
                u, txt = b.split(":", 1)
                extracted_items.append({"user": u.strip(), "text": txt.strip(), "avatar_url": "", "media_url": "", "likes": "52"})
            else:
                extracted_items.append({"user": f"user_{idx+1}", "text": b.strip(), "avatar_url": "", "media_url": "", "likes": "38"})

    unique_rows = []
    seen = set()
    author_av = extracted_items[0].get("avatar_url", "") if extracted_items else ""

    for item in extracted_items:
        cu = item["user"].strip()
        ct = item["text"].strip()
        key = (cu.lower(), ct[:80].lower())
        if key not in seen and (len(ct) > 0 or item.get("media_url")):
            seen.add(key)
            row_id = len(unique_rows)
            role = "Bài đăng chính" if row_id == 0 else f"Bình luận #{row_id}"
            EXTRACTED_META[row_id] = {
                "avatar_url": item.get("avatar_url", ""),
                "media_url": item.get("media_url", ""),
                "author_avatar_url": author_av,
                "likes": item.get("likes", "52"),
                "time": f"{(row_id % 6) + 1} ngày"
            }
            unique_rows.append([True, role, cu, ct])

    if not unique_rows:
        return (
            gr.update(),
            None,
            "⚠️ Không quét được tự động. Bạn có thể dán nhanh bình luận vào ô bên dưới!"
        )

    meta0 = EXTRACTED_META.get(0, {})
    first_card = await render_ultrahd_threads_card_playwright(
        username=unique_rows[0][2],
        content_text=unique_rows[0][3],
        time_str=meta0.get("time", "2 ngày"),
        likes_str=meta0.get("likes", "52"),
        avatar_src=meta0.get("avatar_url", ""),
        media_src=meta0.get("media_url", ""),
        author_avatar_src=meta0.get("author_avatar_url", ""),
        card_idx=0
    )
    return unique_rows, first_card, f"✅ Đã lấy {len(unique_rows)} bình luận chuẩn Ultra-HD (Kèm ảnh đính kèm & Avatar thật)! Click vào từng dòng để xem."

async def on_table_row_clicked(table_data, custom_meme_img, evt: gr.SelectData):
    """Click vào dòng nào trong Form -> Chụp ngay Khung bình luận Ultra-HD sắc nét như hình mẫu"""
    try:
        row_idx = evt.index[0] if isinstance(evt.index, (list, tuple)) else int(evt.index)
        if hasattr(table_data, "iloc"):
            row = table_data.iloc[row_idx].tolist()
        else:
            row = table_data[row_idx]

        username = str(row[2]) if len(row) > 2 else "le.nuageclair_"
        comment_text = str(row[3]) if len(row) > 3 else ""

        meta = EXTRACTED_META.get(row_idx, {})
        media_to_use = custom_meme_img if custom_meme_img else meta.get("media_url", "")

        card_path = await render_ultrahd_threads_card_playwright(
            username=username,
            content_text=comment_text,
            time_str=meta.get("time", "5 ngày"),
            likes_str=meta.get("likes", "52"),
            shares_str="1",
            avatar_src=meta.get("avatar_url", ""),
            media_src=media_to_use,
            author_avatar_src=meta.get("author_avatar_url", ""),
            card_idx=row_idx
        )
        return card_path, f"👁️ Đang xem thẻ bình luận Ultra-HD của: @{username}"
    except Exception as e:
        return None, f"Lỗi hiển thị: {str(e)}"

# ==============================================================================
# XUẤT VIDEO THREADS 9:16 SẮC NÉT KHỚP TỪNG KHUNG HÌNH
# ==============================================================================

def create_sfx_pop(out_wav):
    subprocess.run([
        FFMPEG_EXE, "-y", "-f", "lavfi", "-i", "sine=frequency=580:duration=0.07",
        "-af", "afade=t=in:st=0:d=0.01,afade=t=out:st=0.03:d=0.04,volume=0.28",
        "-ar", "44100", "-ac", "2", out_wav
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return out_wav

async def export_threads_video_ultrahd(table_data, bg_video_file, custom_meme_img, voice_mode, progress=gr.Progress()):
    try:
        rows = table_data.values.tolist() if hasattr(table_data, "values") else (table_data or [])
        selected_rows = []
        for r_idx, r in enumerate(rows):
            if len(r) >= 4:
                is_checked = str(r[0]).lower() in ["true", "1", "yes", "✓"]
                if is_checked and str(r[3]).strip():
                    selected_rows.append({
                        "row_idx": r_idx,
                        "user": str(r[2]).strip() or "threads_user",
                        "text": str(r[3]).strip()
                    })

        if not selected_rows:
            return None, None, "❌ Vui lòng tích chọn ít nhất 1 bình luận trong bảng để xuất video!"

        voices_pool = ["vi-VN-HoaiMyNeural", "vi-VN-NamMinhNeural"]
        if voice_mode == "Chỉ giọng Nữ (Hoài My)":
            voices_pool = ["vi-VN-HoaiMyNeural"]
        elif voice_mode == "Chỉ giọng Nam (Nam Minh)":
            voices_pool = ["vi-VN-NamMinhNeural"]

        sfx_pop = os.path.join(TEMP_DIR, "sfx_pop.wav")
        create_sfx_pop(sfx_pop)

        bg_path = None
        if bg_video_file is not None:
            cand = bg_video_file if isinstance(bg_video_file, str) else getattr(bg_video_file, "name", "")
            if cand and os.path.exists(cand):
                bg_path = cand

        fps = 30
        segment_videos = []
        running_bg_time = 0.0
        bg_total_dur = max(5.0, get_exact_audio_duration(bg_path)) if bg_path else 60.0

        for idx, item in enumerate(selected_rows):
            progress((idx + 0.1) / len(selected_rows), desc=f"Đang chụp thẻ Ultra-HD & đồng bộ giọng đọc #{idx+1} (@{item['user']})...")

            r_idx = item["row_idx"]
            meta = EXTRACTED_META.get(r_idx, {})
            media_to_use = custom_meme_img if (custom_meme_img and idx == 0) else meta.get("media_url", "")

            card_png = await render_ultrahd_threads_card_playwright(
                username=item["user"],
                content_text=item["text"],
                time_str=meta.get("time", f"{(idx % 5) + 1} ngày"),
                likes_str=meta.get("likes", str((idx * 17 + 25) % 150)),
                shares_str="1",
                avatar_src=meta.get("avatar_url", ""),
                media_src=media_to_use,
                author_avatar_src=meta.get("author_avatar_url", ""),
                card_idx=r_idx
            )

            voice_mp3 = os.path.join(TEMP_DIR, f"cmt_voice_{idx}.mp3")
            v_choice = voices_pool[idx % len(voices_pool)]
            await generate_comment_voice_synced(item["text"], voice_mp3, voice_name=v_choice)

            cmt_wav = os.path.join(TEMP_DIR, f"cmt_synced_{idx}.wav")
            subprocess.run([
                FFMPEG_EXE, "-y",
                "-i", sfx_pop, "-i", voice_mp3,
                "-filter_complex", "[0:a][1:a]concat=n=2:v=0:a=1[aout]",
                "-map", "[aout]", "-ar", "44100", "-ac", "2", cmt_wav
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

            exact_dur = max(1.4, get_exact_audio_duration(cmt_wav))
            exact_frames = max(42, int(round(exact_dur * fps)))
            locked_dur = exact_frames / float(fps)

            seg_mp4 = os.path.join(TEMP_DIR, f"cmt_seg_{idx}.mp4")

            if bg_path:
                start_offset = running_bg_time % max(1.0, bg_total_dur - locked_dur - 0.5) if bg_total_dur > locked_dur + 1 else 0.0
                running_bg_time += locked_dur
                vf = (
                    f"[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps={fps}[bg];"
                    f"[1:v]scale=960:-1[card];"
                    f"[bg][card]overlay=x='(W-w)/2':y='(H-h)/2':format=auto[v]"
                )
                cmd = [
                    FFMPEG_EXE, "-y",
                    "-stream_loop", "-1", "-ss", f"{start_offset:.3f}", "-i", bg_path,
                    "-loop", "1", "-framerate", str(fps), "-i", card_png,
                    "-i", cmt_wav,
                    "-filter_complex", vf,
                    "-map", "[v]", "-map", "2:a",
                    "-frames:v", str(exact_frames),
                    "-t", f"{locked_dur:.3f}",
                    "-r", str(fps),
                    "-c:v", "libx264", "-crf", "18", "-preset", "fast", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
                    seg_mp4
                ]
            else:
                vf = (
                    f"color=c=#0f172a:s=1080x1920:r={fps},drawgrid=w=120:h=120:t=2:c=#1e293b@0.8[bg];"
                    f"[0:v]scale=960:-1[card];"
                    f"[bg][card]overlay=x='(W-w)/2':y='(H-h)/2':format=auto[v]"
                )
                cmd = [
                    FFMPEG_EXE, "-y",
                    "-loop", "1", "-framerate", str(fps), "-i", card_png,
                    "-i", cmt_wav,
                    "-filter_complex", vf,
                    "-map", "[v]", "-map", "1:a",
                    "-frames:v", str(exact_frames),
                    "-t", f"{locked_dur:.3f}",
                    "-r", str(fps),
                    "-c:v", "libx264", "-crf", "18", "-preset", "fast", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
                    seg_mp4
                ]

            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
            segment_videos.append(seg_mp4)

        progress(0.92, desc="Đang kết xuất Video Threads Ultra-HD...")
        concat_list = os.path.join(TEMP_DIR, "threads_sync_concat.txt")
        with open(concat_list, "w", encoding="utf-8") as f:
            for sv in segment_videos:
                f.write(f"file '{os.path.abspath(sv).replace(chr(92), '/')}'\n")

        ts = int(time.time())
        final_mp4 = os.path.join(OUTPUT_DIR, f"Threads_UltraHD_{ts}.mp4")
        subprocess.run([
            FFMPEG_EXE, "-y", "-f", "concat", "-safe", "0", "-i", concat_list,
            "-c:v", "libx264", "-crf", "18", "-preset", "fast", "-c:a", "aac", "-b:a", "192k",
            final_mp4
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

        progress(1.0, desc="Hoàn tất 100%!")
        return final_mp4, [final_mp4], f"✅ ĐÃ XUẤT VIDEO THREADS ULTRA-HD ({len(selected_rows)} bình luận)! Lưu tại: {final_mp4}"

    except Exception as e:
        return None, None, f"❌ Chi tiết lỗi: {str(e)}"

CUSTOM_CSS_TOOL2 = """
.gradio-container {
    background: linear-gradient(135deg, #0f172a 0%, #311042 55%, #1e1b4b 100%) !important;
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
.threads-banner h1 { color: #ffffff !important; margin: 0 0 6px 0 !important; font-size: 26px !important; }
.threads-banner p { color: #fce7f3 !important; margin: 0 !important; font-size: 15px !important; }
button.primary {
    background: linear-gradient(90deg, #ec4899 0%, #6366f1 100%) !important;
    border: none !important;
    color: white !important;
    font-weight: 700 !important;
    font-size: 16px !important;
    padding: 14px !important;
    border-radius: 12px !important;
}
"""

DEFAULT_THREADS_DATA = [
    [True, "Bình luận #1", "le.nuageclair_", "tưởng đọc thiếu"],
    [True, "Bình luận #2", "do0.27", "Mẹ đánh không đau bằng ngồi sau con gái"],
    [True, "Bình luận #3", "luat_su_tre", "Nên đọc thông tư 105 để biết phân loại sức khỏe, thông tư 68 để biết được tiêu chuẩn ra làm sao, có giấy khám bệnh gì cứ trình ra hết trong vòng 6 tháng."],
]

custom_theme_2 = gr.themes.Soft(primary_hue="pink", secondary_hue="indigo", neutral_hue="slate")

with gr.Blocks(title="Tool 2: Threads Studio Ultra-HD", theme=custom_theme_2, css=CUSTOM_CSS_TOOL2) as demo2:
    gr.HTML(
        """
        <div class="threads-banner">
            <h1>📱 TOOL 2: THREADS STUDIO ULTRA-HD (CHỤP NÉT CĂNG NHƯ ẢNH MẪU)</h1>
            <p>Chuẩn giao diện Threads 100%: Avatar có dấu '+', tác giả thả tim, logo Threads '@', giữ nguyên ảnh Meme trong bình luận & độ nét Retina 3x</p>
        </div>
        """
    )

    with gr.Row():
        with gr.Column(scale=6):
            with gr.Group():
                with gr.Row():
                    threads_url_in = gr.Textbox(
                        placeholder="🔗 Dán link bài viết Threads vào đây (VD: https://www.threads.net/@.../post/...)",
                        label="Bước 1: Đường link bài viết Threads",
                        scale=4
                    )
                    btn_fetch_threads = gr.Button("📸 QUÉT CMT ULTRA-HD", variant="primary", scale=2)

            with gr.Accordion("🖼️ Tùy chọn: Đính kèm Ảnh Meme vào Bình luận đang chọn (Giống ảnh 'Bún Đá Rau Má')", open=True):
                custom_meme_in = gr.Image(
                    type="filepath",
                    label="Tải ảnh Meme muốn chèn vào bên dưới chữ của bình luận (Nếu bài quét từ link có sẵn ảnh meme, tool sẽ tự lấy)"
                )

            with gr.Accordion("📋 Hoặc dán nhanh danh sách bình luận", open=False):
                raw_paste_in = gr.Textbox(
                    lines=3,
                    placeholder="Mỗi dòng 1 bình luận dạng: ten_tai_khoan: nội dung bình luận...",
                    label="Dán nhanh danh sách bình luận"
                )

            fetch_status = gr.Textbox(
                label="📢 Trạng thái",
                value="💡 Click chuột vào dòng 'le.nuageclair_' trong bảng dưới đây để xem thẻ bình luận chụp nét căng chuẩn Retina!",
                interactive=False
            )

            comments_table = gr.Dataframe(
                headers=["Chọn xuất", "Phân loại", "Tên tài khoản", "Nội dung bình luận"],
                datatype=["bool", "str", "str", "str"],
                value=DEFAULT_THREADS_DATA,
                interactive=True,
                wrap=True,
                label="📋 Bước 2: Form Danh Sách Bình Luận (CLICK vào từng dòng để xem ảnh chụp nét bên phải)"
            )

        with gr.Column(scale=5):
            selected_card_info = gr.Textbox(
                label="👁️ Khung bình luận đang chọn",
                value="Click vào một dòng trong bảng bên trái để xem!",
                interactive=False
            )
            card_preview_img = gr.Image(
                label="🖼️ Thẻ Bình Luận Chụp Chuẩn Ultra-HD (Giống Hệt Hình Mẫu)",
                type="filepath",
                interactive=False
            )

            with gr.Group():
                bg_parkour_in = gr.Video(label="🎮 Bước 3: Tải lên Video Nền 9:16 (Minecraft Parkour... hoặc để trống)")
                voice_threads_in = gr.Radio(
                    choices=[
                        "Đổi giọng Nam & Nữ luân phiên theo từng bình luận",
                        "Chỉ giọng Nữ (Hoài My)",
                        "Chỉ giọng Nam (Nam Minh)"
                    ],
                    value="Đổi giọng Nam & Nữ luân phiên theo từng bình luận",
                    label="🎙️ Chế độ Giọng đọc"
                )
                btn_export_threads = gr.Button("🔥 XUẤT VIDEO THREADS ULTRA-HD", variant="primary")

            threads_vid_out = gr.Video(label="📺 Xem trước Video Threads Hoàn Chỉnh (9:16)")
            threads_file_out = gr.File(label="📥 Tải Video Threads MP4")

    demo2.load(
        fn=lambda tbl, meme: render_ultrahd_threads_card_playwright(
            username=tbl[0][2], content_text=tbl[0][3], media_src=meme or "", card_idx=0
        ),
        inputs=[comments_table, custom_meme_in],
        outputs=[card_preview_img]
    )

    btn_fetch_threads.click(
        fn=extract_real_threads_comments,
        inputs=[threads_url_in, raw_paste_in],
        outputs=[comments_table, card_preview_img, fetch_status]
    )

    comments_table.select(
        fn=on_table_row_clicked,
        inputs=[comments_table, custom_meme_in],
        outputs=[card_preview_img, selected_card_info]
    )

    custom_meme_in.change(
        fn=lambda tbl, meme: render_ultrahd_threads_card_playwright(
            username=tbl[0][2], content_text=tbl[0][3], media_src=meme or "", card_idx=0
        ),
        inputs=[comments_table, custom_meme_in],
        outputs=[card_preview_img]
    )

    btn_export_threads.click(
        fn=export_threads_video_ultrahd,
        inputs=[comments_table, bg_parkour_in, custom_meme_in, voice_threads_in],
        outputs=[threads_vid_out, threads_file_out, fetch_status]
    )

if __name__ == "__main__":
    demo2.launch(server_port=7861, inbrowser=True)