import os
import re
import json
import time
import shutil
import asyncio
import subprocess
import requests
import gradio as gr
from bs4 import BeautifulSoup
import edge_tts
from gtts import gTTS
from PIL import Image, ImageDraw, ImageFont

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
OUTPUT_DIR = os.path.join(BASE_DIR, "VIDEO_THREADS_HOAN_CHINH")
TEMP_DIR = os.path.join(BASE_DIR, "temp_threads_real")
REAL_SHOTS_DIR = os.path.join(TEMP_DIR, "real_dom_shots")
AVATARS_DIR = os.path.join(TEMP_DIR, "real_avatars")

os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(TEMP_DIR, exist_ok=True)
os.makedirs(REAL_SHOTS_DIR, exist_ok=True)
os.makedirs(AVATARS_DIR, exist_ok=True)

# Bộ nhớ đệm lưu ảnh chụp thật và avatar thật từ Threads
REAL_CAPTURED_CARDS = {}
REAL_USER_AVATARS = {}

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

def get_vn_font(size=30, bold=False):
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

def clean_text_safe(text):
    """Làm sạch ký tự lạ tránh lỗi ô vuông [] khi render bằng PIL"""
    allowed = (
        r'[^\w\s,.!?:;\-\'\"()/@+%&*='
        r'àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ'
        r'ÀÁẠẢÃÂẦẤẬẨẪĂẰẮẶẲẴÈÉẸẺẼÊỀẾỆỂỄÌÍỊỈĨÒÓỌỎÕÔỒỐỘỔỖƠỜỚỢỞỠÙÚỤỦŨƯỪỨỰỬỮỲÝỴỶỸĐ]'
    )
    cleaned = re.sub(allowed, ' ', str(text))
    return re.sub(r'\s+', ' ', cleaned).strip()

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
    clean_txt = clean_text_safe(text) or "Bình luận."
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
# XỬ LÝ ẢNH CHỤP THẬT TỪ THREADS & DỰNG KHUNG BÌNH LUẬN SẠCH VỚI AVATAR THẬT
# ==============================================================================

def round_corners_image(pil_img, radius=26):
    """Bo tròn góc mượt mà cho ảnh chụp trực tiếp từ trang Threads"""
    img = pil_img.convert("RGBA")
    w, h = img.size
    mask = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle([0, 0, w, h], radius=radius, fill=255)

    out = Image.new("RGBA", (w + 16, h + 18), (0, 0, 0, 0))
    shadow = Image.new("RGBA", (w, h), (0, 0, 0, 95))
    out.paste(shadow, (8, 10), mask)
    out.paste(img, (0, 0), mask)
    return out

def wrap_text_lines(text, font, max_width, draw):
    words = str(text).split()
    lines, cur = [], ""
    for w in words:
        test = (cur + " " + w).strip()
        bbox = draw.textbbox((0, 0), test, font=font)
        if bbox[2] - bbox[0] <= max_width:
            cur = test
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines if lines else [str(text)]

def create_circular_avatar(avatar_path_or_none, username, size=74):
    """Tạo Avatar hình tròn từ ảnh đại diện thật lấy từ Threads (hoặc chữ cái đầu)"""
    av_img = None
    if avatar_path_or_none and os.path.exists(avatar_path_or_none):
        try:
            av_img = Image.open(avatar_path_or_none).convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
        except Exception:
            av_img = None

    if av_img is None:
        palette = [(24, 119, 242), (235, 64, 52), (46, 160, 67), (142, 68, 173), (230, 126, 34), (16, 163, 127)]
        col = palette[abs(hash(username)) % len(palette)]
        av_img = Image.new("RGBA", (size, size), col)
        d = ImageDraw.Draw(av_img)
        ch = username[0].upper() if username else "U"
        d.text((size // 2, size // 2), ch, font=get_vn_font(size=32, bold=True), fill=(255, 255, 255), anchor="mm")

    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, size, size], fill=255)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(av_img, (0, 0), mask)
    return out

def get_or_render_comment_card(row_idx, username, content_text, card_mode):
    """
    Lấy khung bình luận:
    - Nếu chọn 'Ảnh chụp nguyên bản từ Threads' và có sẵn ảnh chụp DOM thật -> Dùng ảnh chụp thật bo góc.
    - Nếu chọn 'Khung Tối Giản (Avatar + Tên TK + Bình luận)' hoặc bình luận đã chỉnh sửa -> Vẽ khung sạch có Avatar thật.
    """
    clean_user = clean_text_safe(username).lstrip("@") or "threads_user"
    clean_content = clean_text_safe(content_text) or "..."

    # 1. Nếu người dùng chọn dùng ảnh chụp trực tiếp từ web Threads
    if "Ảnh chụp nguyên bản" in str(card_mode) and row_idx in REAL_CAPTURED_CARDS:
        shot_info = REAL_CAPTURED_CARDS[row_idx]
        # Kiểm tra nếu người dùng không sửa nội dung chữ thì trả về đúng ảnh chụp gốc từ Threads
        if os.path.exists(shot_info["path"]) and shot_info["orig_text"][:30] == clean_content[:30]:
            return shot_info["path"]

    # 2. Vẽ Khung bình luận sạch sẽ (Avatar thật + Tên tài khoản + Nội dung bình luận)
    is_dark = "Tối" in str(card_mode)
    bg_fill = (20, 20, 24, 250) if is_dark else (255, 255, 255, 253)
    border_col = (58, 60, 68, 255) if is_dark else (222, 226, 234, 255)
    user_color = (255, 255, 255) if is_dark else (15, 15, 15)
    body_color = (232, 234, 240) if is_dark else (25, 25, 28)

    card_w = 940
    tmp_img = Image.new("RGBA", (card_w, 1000), (0, 0, 0, 0))
    tmp_draw = ImageDraw.Draw(tmp_img)

    font_user = get_vn_font(size=30, bold=True)
    font_body = get_vn_font(size=30, bold=False)

    text_left_x = 128
    wrapped_lines = wrap_text_lines(clean_content, font_body, max_width=card_w - text_left_x - 45, draw=tmp_draw)
    line_h = 44
    body_h = len(wrapped_lines) * line_h
    card_h = max(155, 86 + body_h + 36)

    card = Image.new("RGBA", (card_w, card_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(card)

    draw.rounded_rectangle([8, 12, card_w - 4, card_h - 2], radius=26, fill=(0, 0, 0, 90))
    draw.rounded_rectangle([0, 0, card_w - 12, card_h - 10], radius=26, fill=bg_fill, outline=border_col, width=2)

    # Ghép Avatar thật của tài khoản (nếu quét được từ Threads)
    av_path = REAL_USER_AVATARS.get(clean_user)
    av_circle = create_circular_avatar(av_path, clean_user, size=72)
    card.alpha_composite(av_circle, dest=(32, 30))

    # Tên tài khoản & Nội dung bình luận (Hoàn toàn không có chi tiết rác)
    draw.text((text_left_x, 28), clean_user, font=font_user, fill=user_color)

    curr_y = 76
    for ln in wrapped_lines:
        draw.text((text_left_x, curr_y), ln, font=font_body, fill=body_color)
        curr_y += line_h

    out_path = os.path.join(TEMP_DIR, f"rendered_card_{row_idx}_{int(time.time()*1000)%100000}.png")
    card.save(out_path, "PNG")
    return out_path

# ==============================================================================
# BỘ QUÉT THREADS THẬT: LẤY JSON + AVATAR THẬT + CHỤP ẢNH TRỰC TIẾP TỪNG CMT
# ==============================================================================

def parse_threads_json_with_avatar(obj, collected):
    """Bóc tách Username, Nội dung bình luận và Link Avatar thật từ JSON của Threads"""
    if isinstance(obj, dict):
        user_info = obj.get("user")
        caption_info = obj.get("caption")
        if isinstance(user_info, dict) and isinstance(caption_info, dict):
            uname = user_info.get("username")
            av_url = user_info.get("profile_pic_url")
            ctext = caption_info.get("text")
            if uname and ctext and len(str(ctext).strip()) > 1:
                collected.append({
                    "user": str(uname).strip(),
                    "text": str(ctext).strip(),
                    "avatar_url": str(av_url) if av_url else ""
                })
        for _, v in obj.items():
            parse_threads_json_with_avatar(v, collected)
    elif isinstance(obj, list):
        for item in obj:
            parse_threads_json_with_avatar(item, collected)

def download_avatar_image(username, url):
    if not url or not url.startswith("http"):
        return None
    clean_u = clean_text_safe(username)
    save_p = os.path.join(AVATARS_DIR, f"av_{clean_u}.jpg")
    if os.path.exists(save_p) and os.path.getsize(save_p) > 300:
        return save_p
    try:
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=8)
        if r.status_code == 200 and len(r.content) > 300:
            with open(save_p, "wb") as f:
                f.write(r.content)
            return save_p
    except Exception:
        pass
    return None

async def extract_real_threads_comments(url, raw_pasted_text, card_mode):
    """
    Quét trực tiếp bài viết Threads:
    1. Lấy toàn bộ Tên tài khoản, Nội dung bình luận và tải Avatar thật của từng người.
    2. Chụp ảnh trực tiếp (Element Screenshot) từng khối bình luận thật trên giao diện web Threads.
    """
    global REAL_CAPTURED_CARDS, REAL_USER_AVATARS
    REAL_CAPTURED_CARDS.clear()

    extracted_items = []
    dom_screenshots = []

    if url and url.strip().startswith("http"):
        clean_url = url.strip()
        try:
            from playwright.async_api import async_playwright
            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=True)
                context = await browser.new_context(
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
                    viewport={"width": 820, "height": 1200},
                    device_scale_factor=2  # Chụp ảnh độ nét cao Retina 2x
                )
                page = await context.new_page()
                await page.goto(clean_url, wait_until="networkidle", timeout=28000)
                await page.wait_for_timeout(2000)

                # Ẩn các thanh điều hướng/banner đăng nhập của Threads để chụp ảnh bình luận thật sạch 100%
                await page.add_style_tag(content="""
                    header, nav, [role="banner"], [role="dialog"] { display: none !important; }
                """)

                # Cuộn nhẹ để tải hết ảnh đại diện và bình luận
                for _ in range(2):
                    await page.mouse.wheel(0, 900)
                    await page.wait_for_timeout(700)
                await page.evaluate("window.scrollTo(0, 0)")
                await page.wait_for_timeout(500)

                # 1. Trích xuất dữ liệu chuẩn từ JSON ẩn của Threads
                html_content = await page.content()
                soup = BeautifulSoup(html_content, "html.parser")
                for script_tag in soup.find_all("script", {"type": "application/json"}):
                    try:
                        data = json.loads(script_tag.string or "")
                        parse_threads_json_with_avatar(data, extracted_items)
                    except Exception:
                        pass

                # 2. Chụp ảnh trực tiếp từng khối bình luận thật trên trang (DOM Containers)
                containers = await page.query_selector_all('[data-pressable-container="true"]')
                for idx, c in enumerate(containers[:25]):
                    try:
                        box = await c.bounding_box()
                        if box and box["width"] > 250 and 45 < box["height"] < 650:
                            raw_shot = os.path.join(REAL_SHOTS_DIR, f"raw_dom_{idx}.png")
                            await c.screenshot(path=raw_shot)

                            # Bo tròn góc ảnh chụp thật từ Threads
                            pil_shot = Image.open(raw_shot)
                            rounded_shot = round_corners_image(pil_shot, radius=24)
                            final_shot_path = os.path.join(REAL_SHOTS_DIR, f"real_cmt_card_{idx}_{int(time.time())}.png")
                            rounded_shot.save(final_shot_path, "PNG")

                            inner_txt = await c.inner_text()
                            dom_screenshots.append((final_shot_path, inner_txt))

                            # Nếu JSON bị ẩn, lấy luôn text và avatar từ DOM
                            if not extracted_items:
                                lines = [l.strip() for l in inner_txt.splitlines() if l.strip()]
                                if len(lines) >= 2:
                                    u_cand = lines[0].split()[0]
                                    body_lines = [
                                        l for l in lines[1:]
                                        if not re.match(r'^(\d+\s*(?:giờ|phút|ngày|tuần|h|m|d|w)|\d+\s*(?:lượt thích|likes?|trả lời))$', l.lower())
                                        and not l.isdigit()
                                    ]
                                    if body_lines:
                                        img_el = await c.query_selector("img")
                                        av_src = await img_el.get_attribute("src") if img_el else ""
                                        extracted_items.append({
                                            "user": u_cand,
                                            "text": " ".join(body_lines),
                                            "avatar_url": av_src or ""
                                        })
                    except Exception:
                        continue

                await browser.close()
        except Exception:
            pass

    # Dự phòng nếu người dùng dán nhanh văn bản
    if raw_pasted_text and raw_pasted_text.strip():
        blocks = [b.strip() for b in re.split(r'\n\s*\n|\n', raw_pasted_text.strip()) if b.strip()]
        for idx, b in enumerate(blocks):
            if ":" in b and len(b.split(":")[0]) < 30:
                u, txt = b.split(":", 1)
                extracted_items.append({"user": u.strip(), "text": txt.strip(), "avatar_url": ""})
            else:
                extracted_items.append({"user": f"user_{idx+1}", "text": b.strip(), "avatar_url": ""})

    # Lọc trùng lặp và tải Avatar thật của từng người bình luận
    unique_rows = []
    seen = set()
    for item in extracted_items:
        cu = clean_text_safe(item["user"])
        ct = clean_text_safe(item["text"])
        key = (cu.lower(), ct[:80].lower())
        if key not in seen and len(ct) > 1:
            seen.add(key)
            row_id = len(unique_rows)
            role = "Bài đăng chính" if row_id == 0 else f"Bình luận #{row_id}"

            # Tải Avatar thật từ Threads về máy
            if item.get("avatar_url"):
                av_local = download_avatar_image(cu, item["avatar_url"])
                if av_local:
                    REAL_USER_AVATARS[cu] = av_local

            # Khớp ảnh chụp thật từ DOM với dòng bình luận tương ứng
            for shot_path, dom_txt in dom_screenshots:
                if cu.lower() in dom_txt.lower() and ct[:18].lower() in clean_text_safe(dom_txt).lower():
                    REAL_CAPTURED_CARDS[row_id] = {"path": shot_path, "orig_text": ct}
                    break

            unique_rows.append([True, role, cu, ct])

    if not unique_rows:
        return (
            gr.update(),
            None,
            "⚠️ Không quét được tự động do bài viết giới hạn quyền riêng tư. Bạn có thể copy chữ từ trang Threads dán vào ô 'Dán nhanh danh sách bình luận' bên dưới!"
        )

    first_card = get_or_render_comment_card(0, unique_rows[0][2], unique_rows[0][3], card_mode)
    num_real_shots = len(REAL_CAPTURED_CARDS)
    status = (
        f"✅ Đã lấy {len(unique_rows)} bình luận thật từ Threads (Đã chụp trực tiếp {num_real_shots} khung bình luận gốc & Avatar thật)! "
        f"Hãy CLICK vào từng dòng trong bảng để xem khung bình luận."
    )
    return unique_rows, first_card, status

def on_table_row_clicked(table_data, card_mode, evt: gr.SelectData):
    try:
        row_idx = evt.index[0] if isinstance(evt.index, (list, tuple)) else int(evt.index)
        if hasattr(table_data, "iloc"):
            row = table_data.iloc[row_idx].tolist()
        else:
            row = table_data[row_idx]

        username = str(row[2]) if len(row) > 2 else "threads_user"
        comment_text = str(row[3]) if len(row) > 3 else ""

        card_img_path = get_or_render_comment_card(row_idx, username, comment_text, card_mode)
        is_dom_shot = ("Ảnh chụp nguyên bản" in str(card_mode)) and (row_idx in REAL_CAPTURED_CARDS)
        badge = "📸 [Ảnh chụp trực tiếp từ web Threads]" if is_dom_shot else "✨ [Khung bình luận sạch + Avatar thật]"
        return card_img_path, f"👁️ Đang xem: @{username} — {badge}"
    except Exception as e:
        return None, f"Lỗi hiển thị khung hình: {str(e)}"

# ==============================================================================
# XUẤT VIDEO THREADS 9:16 KHỚP TỪNG KHUNG HÌNH TỪNG BÌNH LUẬN
# ==============================================================================

def create_sfx_pop(out_wav):
    subprocess.run([
        FFMPEG_EXE, "-y", "-f", "lavfi", "-i", "sine=frequency=580:duration=0.07",
        "-af", "afade=t=in:st=0:d=0.01,afade=t=out:st=0.03:d=0.04,volume=0.28",
        "-ar", "44100", "-ac", "2", out_wav
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return out_wav

async def export_threads_video_frame_synced(table_data, bg_video_file, voice_mode, card_mode, progress=gr.Progress()):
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
            progress((idx + 0.1) / len(selected_rows), desc=f"Đang dựng bình luận #{idx+1} (@{item['user']})...")

            card_png = get_or_render_comment_card(item["row_idx"], item["user"], item["text"], card_mode)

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
                    f"[1:v]scale=940:-1[card];"
                    f"[bg][card]overlay=x='(W-w)/2':y='(H-h)/2'[v]"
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
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
                    seg_mp4
                ]
            else:
                vf = (
                    f"color=c=#0f172a:s=1080x1920:r={fps},drawgrid=w=120:h=120:t=2:c=#1e293b@0.8[bg];"
                    f"[0:v]scale=940:-1[card];"
                    f"[bg][card]overlay=x='(W-w)/2':y='(H-h)/2'[v]"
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
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
                    seg_mp4
                ]

            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
            segment_videos.append(seg_mp4)

        progress(0.92, desc="Đang đóng gói Video Threads MP4 hoàn chỉnh...")
        concat_list = os.path.join(TEMP_DIR, "threads_sync_concat.txt")
        with open(concat_list, "w", encoding="utf-8") as f:
            for sv in segment_videos:
                f.write(f"file '{os.path.abspath(sv).replace(chr(92), '/')}'\n")

        ts = int(time.time())
        final_mp4 = os.path.join(OUTPUT_DIR, f"Threads_Real_Video_{ts}.mp4")
        subprocess.run([
            FFMPEG_EXE, "-y", "-f", "concat", "-safe", "0", "-i", concat_list,
            "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-b:a", "192k",
            final_mp4
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

        progress(1.0, desc="Hoàn tất 100%!")
        return final_mp4, [final_mp4], f"✅ ĐÃ XUẤT VIDEO THREADS ({len(selected_rows)} bình luận)! Lưu tại: {final_mp4}"

    except Exception as e:
        return None, None, f"❌ Chi tiết lỗi: {str(e)}"

CUSTOM_CSS_TOOL2 = """
.gradio-container {
    background: linear-gradient(135deg, #18181b 0%, #2e1065 55%, #4c0519 100%) !important;
    font-family: 'Segoe UI', Inter, sans-serif !important;
}
.threads-banner {
    background: linear-gradient(90deg, #7c3aed, #db2777, #ea580c);
    padding: 22px 28px;
    border-radius: 18px;
    color: white !important;
    box-shadow: 0 10px 28px rgba(219, 39, 119, 0.35);
    margin-bottom: 18px;
    border: 1px solid rgba(255,255,255,0.2);
}
.threads-banner h1 { color: #ffffff !important; margin: 0 0 6px 0 !important; font-size: 26px !important; }
.threads-banner p { color: #fce7f3 !important; margin: 0 !important; font-size: 15px !important; }
button.primary {
    background: linear-gradient(90deg, #ec4899 0%, #8b5cf6 100%) !important;
    border: none !important;
    color: white !important;
    font-weight: 700 !important;
    font-size: 16px !important;
    padding: 14px !important;
    border-radius: 12px !important;
    box-shadow: 0 6px 20px rgba(236, 72, 153, 0.45) !important;
}
"""

DEFAULT_THREADS_DATA = [
    [True, "Bài đăng chính", "chuyen_kham_nvqs", "Sau này ai đi khám nghĩa vụ quân sự thì đừng lo cái văn cận 3 độ thiếu quân vẫn đi nha. Năm ngoái tôi cận 4,25 độ đem giấy bệnh viện mắt theo mà ông khám nói cái văn y như trên và tôi chỉ nhẹ nhàng đọc hết cái thông tư..."],
    [True, "Bình luận #1", "do0.27", "Mẹ đánh không đau bằng ngồi sau con gái"],
    [True, "Bình luận #2", "luat_su_tre", "Nên đọc thông tư 105 để biết phân loại sức khỏe, thông tư 68 để biết được tiêu chuẩn ra làm sao, có giấy khám bệnh gì cứ trình ra hết trong vòng 6 tháng."],
    [True, "Bình luận #3", "hoang_nam_2k", "Cứ đi khám bệnh viện mắt tuyến trên cầm theo giấy đo độ cận rõ ràng, vào phòng khám người ta đo lại mà lệch quá thì cứ đem thông tư ra nói chuyện đàng hoàng lịch sự!"]
]

custom_theme_2 = gr.themes.Soft(primary_hue="pink", secondary_hue="violet", neutral_hue="zinc")

with gr.Blocks(title="Tool 2: Threads Studio Real-Capture Pro", theme=custom_theme_2, css=CUSTOM_CSS_TOOL2) as demo2:
    gr.HTML(
        """
        <div class="threads-banner">
            <h1>📱  THREADS STUDIO REAL-CAPTURE PRO</h1>
            <p>Tự động lấy bình luận thật, tải Avatar thật & chụp trực tiếp khung bình luận nguyên bản từ trang Threads</p>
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
                    btn_fetch_threads = gr.Button("📸 QUÉT LINK THREADS", variant="primary", scale=2)

                card_mode_radio = gr.Radio(
                    choices=[
                        "Ảnh chụp nguyên bản từ Threads (Nếu quét bằng Link) / Khung Sáng có Avatar thật",
                        "Khung Tối Giản Sáng (Chỉ Avatar thật + Tên TK + Bình luận)",
                        "Khung Tối Giản Tối (Dark Mode - Chỉ Avatar thật + Tên TK + Bình luận)"
                    ],
                    value="Ảnh chụp nguyên bản từ Threads (Nếu quét bằng Link) / Khung Sáng có Avatar thật",
                    label="🎨 Chế độ hiển thị Khung bình luận"
                )

            with gr.Accordion("📋 Hoặc dán nhanh danh sách bình luận", open=False):
                raw_paste_in = gr.Textbox(
                    lines=3,
                    placeholder="Mỗi dòng 1 bình luận dạng: ten_tai_khoan: nội dung bình luận...",
                    label="Dán nhanh danh sách bình luận"
                )

            fetch_status = gr.Textbox(
                label="📢 Trạng thái",
                value="💡 Dán link bài viết Threads rồi bấm nút Quét để lấy toàn bộ bình luận thật & chụp khung bình luận trực tiếp từ Threads!",
                interactive=False
            )

            comments_table = gr.Dataframe(
                headers=["Chọn xuất", "Phân loại", "Tên tài khoản", "Nội dung bình luận"],
                datatype=["bool", "str", "str", "str"],
                value=DEFAULT_THREADS_DATA,
                interactive=True,
                wrap=True,
                label="📋 Bước 2: Form Danh Sách Bình Luận (CLICK vào từng dòng để xem Khung bình luận bên phải)"
            )

        with gr.Column(scale=5):
            selected_card_info = gr.Textbox(
                label="👁️ Khung bình luận đang chọn",
                value="Click vào một dòng trong bảng bên trái để xem trước!",
                interactive=False
            )
            card_preview_img = gr.Image(
                label="🖼️ Khung Hình Bình Luận Lấy Từ Threads",
                type="filepath",
                interactive=False
            )

            with gr.Group():
                bg_parkour_in = gr.Video(label="🎮 Bước 3: Tải lên Video Nền 9:16 ")
                voice_threads_in = gr.Radio(
                    choices=[
                        "Đổi giọng Nam & Nữ luân phiên theo từng bình luận",
                        "Chỉ giọng Nữ (Hoài My)",
                        "Chỉ giọng Nam (Nam Minh)"
                    ],
                    value="Đổi giọng Nam & Nữ luân phiên theo từng bình luận",
                    label="🎙️ Chế độ Giọng đọc"
                )
                btn_export_threads = gr.Button("🔥 XUẤT VIDEO THREADS KHỚP TỪNG KHUNG HÌNH", variant="primary")

            threads_vid_out = gr.Video(label="📺 Xem trước Video Threads Hoàn Chỉnh (9:16)")
            threads_file_out = gr.File(label="📥 Tải Video Threads MP4")

    demo2.load(
        fn=lambda tbl, mode: get_or_render_comment_card(1, tbl[1][2], tbl[1][3], mode),
        inputs=[comments_table, card_mode_radio],
        outputs=[card_preview_img]
    )

    btn_fetch_threads.click(
        fn=extract_real_threads_comments,
        inputs=[threads_url_in, raw_paste_in, card_mode_radio],
        outputs=[comments_table, card_preview_img, fetch_status]
    )

    comments_table.select(
        fn=on_table_row_clicked,
        inputs=[comments_table, card_mode_radio],
        outputs=[card_preview_img, selected_card_info]
    )

    card_mode_radio.change(
        fn=lambda tbl, mode: get_or_render_comment_card(0, tbl[0][2], tbl[0][3], mode),
        inputs=[comments_table, card_mode_radio],
        outputs=[card_preview_img]
    )

    btn_export_threads.click(
        fn=export_threads_video_frame_synced,
        inputs=[comments_table, bg_parkour_in, voice_threads_in, card_mode_radio],
        outputs=[threads_vid_out, threads_file_out, fetch_status]
    )

if __name__ == "__main__":
    demo2.launch(server_port=7861, inbrowser=True)