import os
import io
import json
import time
import random
import string
import logging
import subprocess
import gc
import yt_dlp
import asyncio
import smtplib
import requests
from PIL import Image, ImageDraw
from email.message import EmailMessage
from threading import Thread
from flask import Flask, send_from_directory, render_template_string, request, jsonify

# إعداد التسجيل (Logging)
logging.basicConfig(format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', level=logging.INFO)
logger = logging.getLogger(__name__)

# مجلدات الملفات
UPLOAD_FOLDER = 'temp_uploads'
RECEIPTS_FOLDER = 'receipts_uploads'
for folder in [UPLOAD_FOLDER, RECEIPTS_FOLDER]:
    if not os.path.exists(folder):
        os.makedirs(folder)

DATA_FILE = "database.json"
COUNTER_FILE = "stats.json"

# جلب متغيرات البيئة من Render / Environment Variables
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
WEB_SITE_URL = os.getenv("WEB_SITE_URL", "https://ab-rbx9.onrender.com").rstrip('/')
STC_PAY_NUM = os.getenv("STC_PAY_NUMBER", "لم يحدد")
IBAN_NUM = os.getenv("IBAN_NUMBER", "لم يحدد")
BOT_NAME = os.getenv("BOT_USERNAME", "")
FORCE_CHANNEL = os.getenv("FORCE_CHANNEL", "")  # معرف القناة للاشتراك الإجباري مثل @channel

SMTP_EMAIL = os.getenv("SMTP_EMAIL", "")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")

# ==========================================
# إدارة قاعدة البيانات والبيانات المحفوظة
# ==========================================
def load_db():
    if os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception: pass
    return {"users": [], "vips": [], "codes": [], "banned": [], "processed_payments": [], "fn_skins": []}

def save_db(db):
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=4)

def is_vip(user_id):
    db = load_db()
    return (user_id in db.get("vips", [])) or (user_id == ADMIN_ID)

def is_banned(user_id):
    db = load_db()
    return user_id in db.get("banned", [])

def increment_stats():
    stats = {"downloads": 0}
    if os.path.exists(COUNTER_FILE):
        try:
            with open(COUNTER_FILE, 'r') as f: stats = json.load(f)
        except Exception: pass
    stats["downloads"] = stats.get("downloads", 0) + 1
    with open(COUNTER_FILE, 'w') as f: json.dump(stats, f)
    return stats["downloads"]

def get_stats_count():
    if os.path.exists(COUNTER_FILE):
        try:
            with open(COUNTER_FILE, 'r') as f: return json.load(f).get("downloads", 0)
        except Exception: pass
    return 0

def send_email_receipt(to_email, subject, body, attachment_path=None):
    if not SMTP_EMAIL or not SMTP_PASSWORD:
        return False
    try:
        msg = EmailMessage()
        msg['Subject'] = subject
        msg['From'] = SMTP_EMAIL
        msg['To'] = to_email
        msg.set_content(body)
        
        if attachment_path and os.path.exists(attachment_path):
            with open(attachment_path, 'rb') as f:
                file_data = f.read()
                msg.add_attachment(file_data, maintype='image', subtype='png', filename='receipt.png')
                
        with smtplib.SMTP_SSL('smtp.gmail.com', 465) as server:
            server.login(SMTP_EMAIL, SMTP_PASSWORD)
            server.send_message(msg)
        return True
    except Exception as e:
        logger.error(f"Email error: {e}")
        return False

def build_locker_image(items):
    cols = 8
    cell_w, cell_h = 150, 170
    padding = 12
    header_h = 85

    rows = max(1, (len(items) + cols - 1) // cols)
    total_w = cols * cell_w + (cols + 1) * padding
    total_h = header_h + rows * cell_h + (rows + 1) * padding

    canvas = Image.new("RGB", (total_w, total_h), (10, 10, 12))
    draw = ImageDraw.Draw(canvas)

    draw.text((25, 28), f"LOCKER ITEMS ({len(items)})", fill=(255, 255, 255))

    for idx, item in enumerate(items):
        r = idx // cols
        c = idx % cols
        x = padding + c * (cell_w + padding)
        y = header_h + padding + r * (cell_h + padding)

        draw.rectangle([x, y, x + cell_w, y + cell_h], fill=(24, 24, 28), outline=(65, 65, 75))

        img_url = item.get("image_url", "").strip()
        if img_url.startswith("http"):
            try:
                resp = requests.get(img_url, timeout=6)
                if resp.status_code == 200:
                    icon = Image.open(io.BytesIO(resp.content)).convert("RGBA")
                    icon = icon.resize((105, 105))
                    canvas.paste(icon, (x + 22, y + 8), icon)
            except Exception:
                pass

        name = str(item.get("name", "ITEM"))[:16]
        tag = str(item.get("tag", ""))[:16]
        draw.text((x + 8, y + 122), name, fill=(255, 255, 255))
        draw.text((x + 8, y + 144), tag, fill=(241, 196, 15))

    out = io.BytesIO()
    out.name = "locker_grid.png"
    canvas.save(out, format="PNG")
    out.seek(0)
    return out

# ==========================================
# 1. واجهة الموقع التفاعلي (Flask HTML)
# ==========================================
app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 50 * 1024 * 1024

HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>منصة VIP | التحميل والاشتراكات 🇸🇦</title>
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.rtl.min.css" rel="stylesheet">
    <link href="https://fonts.googleapis.com/css2?family=Cairo:wght@400;600;800;900&display=swap" rel="stylesheet">
    <style>
        * { font-family: 'Cairo', sans-serif; }
        body {
            background: linear-gradient(135deg, #0a1f14 0%, #05100a 100%);
            color: #ffffff;
            min-height: 100vh;
            display: flex;
            flex-direction: column;
        }
        .header-section { padding: 30px 20px 10px; text-align: center; }
        .brand-badge {
            background: rgba(25, 135, 84, 0.2);
            border: 1px solid #198754;
            color: #2ecc71;
            padding: 6px 18px;
            border-radius: 50px;
            font-size: 0.9rem;
            display: inline-block;
            margin-bottom: 15px;
        }
        .hero-title {
            font-size: 2.2rem;
            font-weight: 900;
            background: linear-gradient(45deg, #f1c40f, #2ecc71, #ffffff);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
        }
        .tool-card {
            background: rgba(255, 255, 255, 0.04);
            border: 1px solid rgba(255, 255, 255, 0.1);
            border-radius: 20px;
            padding: 25px;
            backdrop-filter: blur(10px);
            margin-bottom: 30px;
        }
        .nav-pills .nav-link {
            color: #a0aec0;
            background: rgba(255, 255, 255, 0.05);
            border-radius: 12px;
            margin: 0 4px;
            font-weight: 700;
            padding: 10px 20px;
        }
        .nav-pills .nav-link.active {
            background-color: #198754 !important;
            color: white !important;
        }
        .form-control, .form-select {
            background: rgba(0, 0, 0, 0.5) !important;
            border: 1px solid rgba(255, 255, 255, 0.2) !important;
            color: white !important;
            border-radius: 12px;
            padding: 12px 18px;
        }
        .btn-green {
            background: #198754; color: white; font-weight: 700;
            padding: 12px 28px; border-radius: 12px; border: none;
        }
        .btn-green:hover { background: #146c43; color: white; }
        
        .plan-card {
            background: rgba(255, 255, 255, 0.03);
            border: 1px solid rgba(255, 255, 255, 0.12);
            border-radius: 16px;
            padding: 20px;
            height: 100%;
            display: flex;
            flex-direction: column;
            position: relative;
        }
        .plan-card.featured {
            background: rgba(241, 196, 15, 0.07);
            border: 2px solid #f1c40f;
        }
        .plan-badge {
            position: absolute;
            top: -12px;
            left: 50%;
            transform: translateX(-50%);
            background: #f1c40f;
            color: #000;
            font-weight: 900;
            font-size: 0.75rem;
            padding: 4px 12px;
            border-radius: 20px;
        }
        .plan-title { font-weight: 800; font-size: 1.2rem; margin-bottom: 5px; }
        .old-price { text-decoration: line-through; color: #888; font-size: 0.9rem; margin-left: 5px; }
        .plan-price { font-size: 1.8rem; font-weight: 900; color: #2ecc71; }
        .plan-card.featured .plan-price { color: #f1c40f; }
        .feature-item { font-size: 0.85rem; margin-bottom: 8px; color: #cbd5e0; }
        
        footer { margin-top: auto; border-top: 1px solid rgba(255, 255, 255, 0.08); padding: 20px 0; text-align: center; color: #718096; }
    </style>
</head>
<body>

    <div class="container header-section">
        <div class="brand-badge">👑 المنصة الملكية - VIP Access</div>
        <h1 class="hero-title">خيارات الاشتراك والتحميل الفوري</h1>
    </div>

    <div class="container col-lg-9">
        <ul class="nav nav-pills justify-content-center mb-4" id="pills-tab">
            <li class="nav-item">
                <button class="nav-link active" id="tab-download" data-bs-toggle="pill" data-bs-target="#content-download">📥 تحميل مقطع</button>
            </li>
            <li class="nav-item">
                <button class="nav-link" id="tab-enhance" data-bs-toggle="pill" data-bs-target="#content-enhance">⚡ توضيح فيديو</button>
            </li>
            <li class="nav-item">
                <button class="nav-link text-warning fw-bold" id="tab-vip" data-bs-toggle="pill" data-bs-target="#content-vip">⭐ خطط الاشتراكات والدفع</button>
            </li>
        </ul>

        <div class="tab-content">
            <div class="tab-pane fade show active" id="content-download">
                <div class="tool-card">
                    <h4 class="fw-bold text-center mb-3">📥 تنزيل مقطع من الرابط</h4>
                    <div class="input-group mb-3">
                        <input type="url" id="dl-url" class="form-control" placeholder="أدخل رابط المقطع هنا...">
                        <button class="btn btn-green" id="btn-dl" onclick="processDownload()">تحميل الآن</button>
                    </div>
                    <div id="dl-status" class="mt-3 text-center"></div>
                </div>
            </div>

            <div class="tab-pane fade" id="content-enhance">
                <div class="tool-card">
                    <h4 class="fw-bold text-center mb-3">⚡ توضيح ورفع دقة الفيديو</h4>
                    <div class="mb-3">
                        <input class="form-control" type="file" id="enhance-file" accept="video/*">
                    </div>
                    <button class="btn btn-green w-100" id="btn-enhance" onclick="processEnhance()">توضيح المقطع الآن</button>
                    <div id="enhance-status" class="mt-4 text-center"></div>
                </div>
            </div>

            <div class="tab-pane fade" id="content-vip">
                <div class="tool-card">
                    <h4 class="fw-bold text-center text-warning mb-2">⭐ اختار باقة الاشتراك المناسبة لك</h4>
                    <p class="text-center text-muted fs-7 mb-4">تفعيل آلي فور التحويل والدفع</p>
                    
                    <div class="row g-3 mb-4">
                        <div class="col-md-4">
                            <div class="plan-card">
                                <div class="plan-title text-info">🔹 الباقة العادية</div>
                                <div class="mb-2"><span class="plan-price">9</span> <small class="text-white">ريال / شهرياً</small></div>
                                <hr class="border-secondary my-2">
                                <div class="feature-item">✔ تنزيل بدون حقوق</div>
                                <div class="feature-item">✔ دقة HD عالية</div>
                            </div>
                        </div>

                        <div class="col-md-4">
                            <div class="plan-card">
                                <div class="plan-title text-success">🔸 الباقة المتوسطة</div>
                                <div class="mb-2"><span class="plan-price">19</span> <small class="text-white">ريال / شهرياً</small></div>
                                <hr class="border-secondary my-2">
                                <div class="feature-item">✔ Full HD 1080p</div>
                                <div class="feature-item">✔ استخراج الصوت MP3</div>
                            </div>
                        </div>

                        <div class="col-md-4">
                            <div class="plan-card featured">
                                <div class="plan-badge">خصم 35% 🔥</div>
                                <div class="plan-title text-warning">👑 الباقة الفاخرة</div>
                                <div class="mb-2">
                                    <span class="old-price">45 ريال</span>
                                    <span class="plan-price">29</span> <small class="text-white">ريال / شهرياً</small>
                                </div>
                                <hr class="border-warning my-2">
                                <div class="feature-item">🌟 الـ 12 ميزة كاملة + Ultra-HD 4K</div>
                            </div>
                        </div>
                    </div>

                    <div class="p-3 mb-4 border border-warning rounded-3" style="background: rgba(241, 196, 15, 0.05);">
                        <h6 class="fw-bold text-warning mb-2">💳 بيانات التحويل والدفع:</h6>
                        <p class="mb-1">📲 <b>STC Pay:</b> <code class="fs-6 text-white">{{ stc_pay }}</code></p>
                        <p class="mb-0">🏦 <b>الآيبان:</b> <code class="fs-6 text-white">{{ iban }}</code></p>
                    </div>

                    <form id="vip-form" onsubmit="submitReceipt(event)">
                        <div class="mb-3">
                            <label class="form-label fw-bold text-warning">📌 اختر الباقة:</label>
                            <select id="vip-plan" class="form-select" required>
                                <option value="🔹 الباقة العادية (9 ريال / شهرياً)">🔹 الباقة العادية - 9 ريال / شهرياً</option>
                                <option value="🔸 الباقة المتوسطة (19 ريال / شهرياً)">🔸 الباقة المتوسطة - 19 ريال / شهرياً</option>
                                <option value="👑 الباقة الفاخرة (29 ريال / شهرياً)" selected>👑 الباقة الفاخرة - 29 ريال / شهرياً</option>
                                <option value="👑 الباقة الفاخرة مدى الحياة (79 ريال)">👑 الباقة الفاخرة - 79 ريال / مدى الحياة</option>
                            </select>
                        </div>
                        <div class="mb-3">
                            <label class="form-label">معرف حسابك في تيليجرام (ID):</label>
                            <input type="text" id="vip-user-id" class="form-control" placeholder="مثال: 5310636822" required>
                        </div>
                        <div class="mb-3">
                            <label class="form-label">البريد الإلكتروني / الجوال:</label>
                            <input type="text" id="vip-contact" class="form-control" placeholder="إيميلك أو رقمك لاستلام الإيصال" required>
                        </div>
                        <div class="mb-3">
                            <label class="form-label">صورة الإيصال:</label>
                            <input type="file" id="vip-receipt" class="form-control" accept="image/*" required>
                        </div>
                        <button type="submit" class="btn btn-warning w-100 fw-bold fs-6 py-2" id="btn-vip-sub">📤 إرسال الإيصال للتفعيل</button>
                    </form>
                    <div id="vip-status" class="mt-3 text-center"></div>
                </div>
            </div>
        </div>
    </div>

    <footer>
        <p class="mb-0">جميع الحقوق محفوظة © 2026 | منصة VIP</p>
    </footer>

    <script src="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/js/bootstrap.bundle.min.js"></script>
    <script>
        async function processDownload() {
            const url = document.getElementById('dl-url').value;
            const status = document.getElementById('dl-status');
            if (!url) { alert('يرجى إدخال الرابط'); return; }
            status.innerHTML = '<div class="spinner-border text-success"></div> <p class="mt-2 text-warning">جاري التنزيل...</p>';
            try {
                const res = await fetch('/api/web_download', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({url: url})
                });
                const data = await res.json();
                if (data.success) {
                    status.innerHTML = `<a href="${data.url}" class="btn btn-success" download>✅ تنزيل الفيديو</a>`;
                } else {
                    status.innerHTML = `<span class="text-danger">❌ ${data.error}</span>`;
                }
            } catch(e) { status.innerHTML = '<span class="text-danger">❌ حدث خطأ.</span>'; }
        }

        async function processEnhance() {
            const fileInput = document.getElementById('enhance-file');
            const status = document.getElementById('enhance-status');
            if (!fileInput.files[0]) { alert('اختر ملف فيديو'); return; }
            const formData = new FormData();
            formData.append('video', fileInput.files[0]);
            status.innerHTML = '<div class="spinner-border text-success"></div> <p class="mt-2 text-warning">جاري توضيح الفيديو...</p>';
            try {
                const res = await fetch('/api/web_enhance', { method: 'POST', body: formData });
                const data = await res.json();
                if (data.success) {
                    status.innerHTML = `<a href="${data.url}" class="btn btn-success" download>📥 تحميل الموضح</a>`;
                } else { status.innerHTML = `<span class="text-danger">❌ ${data.error}</span>`; }
            } catch(e) { status.innerHTML = '<span class="text-danger">❌ تعذر التوضيح.</span>'; }
        }

        async function submitReceipt(e) {
            e.preventDefault();
            const plan = document.getElementById('vip-plan').value;
            const userId = document.getElementById('vip-user-id').value;
            const contact = document.getElementById('vip-contact').value;
            const fileInput = document.getElementById('vip-receipt');
            const status = document.getElementById('vip-status');
            const btn = document.getElementById('btn-vip-sub');

            if (!fileInput.files[0]) { alert('اختر صورة الإيصال'); return; }

            const formData = new FormData();
            formData.append('plan', plan);
            formData.append('user_info', userId);
            formData.append('contact', contact);
            formData.append('receipt', fileInput.files[0]);

            btn.disabled = true;
            status.innerHTML = '<div class="spinner-border text-warning"></div> <p class="mt-2 text-warning">جاري إرسال الإيصال...</p>';

            try {
                const res = await fetch('/api/web_pay_receipt', { method: 'POST', body: formData });
                const data = await res.json();
                if (data.success) {
                    status.innerHTML = '<div class="alert alert-success">✅ تم إرسال الإيصال بنجاح! سيتم التفعيل فوراً.</div>';
                } else {
                    status.innerHTML = `<div class="alert alert-danger">❌ ${data.error}</div>`;
                }
            } catch(e) {
                status.innerHTML = '<div class="alert alert-danger">❌ حدث خطأ أثناء الإرسال.</div>';
            }
            btn.disabled = false;
        }
    </script>
</body>
</html>
"""

# ==========================================
# 2. مسارات Flask المعالجة (تنزيل، توضيح، إيصالات، وWebhook الدفع)
# ==========================================
telegram_app_instance = None

@app.route('/')
def home():
    return render_template_string(
        HTML_TEMPLATE,
        bot_username=BOT_NAME,
        stc_pay=STC_PAY_NUM,
        iban=IBAN_NUM
    )

@app.route('/uploads/<filename>')
def uploaded_file(filename):
    return send_from_directory(UPLOAD_FOLDER, filename)

@app.route('/api/web_download', methods=['POST'])
def web_download():
    data = request.json or {}
    url = data.get('url')
    if not url: return jsonify({'success': False, 'error': 'الرابط مفقود'})
    try:
        timestamp = int(time.time())
        out_name = f"web_dl_{timestamp}.mp4"
        out_path = os.path.join(UPLOAD_FOLDER, out_name)
        
        ydl_opts = {
            'format': 'best[filesize<40M]/best',
            'outtmpl': out_path,
            'quiet': True,
            'no_warnings': True
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl: ydl.download([url])
        
        increment_stats()
        gc.collect()
        return jsonify({'success': True, 'url': f'/uploads/{out_name}'})
    except Exception:
        gc.collect()
        return jsonify({'success': False, 'error': 'فشل تنزيل المقطع أو حجمه كبير جداً.'})

@app.route('/api/web_enhance', methods=['POST'])
def web_enhance():
    if 'video' not in request.files: return jsonify({'success': False, 'error': 'لم يتم اختيار فيديو'})
    file = request.files['video']
    timestamp = int(time.time())
    in_path = os.path.join(UPLOAD_FOLDER, f"in_{timestamp}.mp4")
    out_path = os.path.join(UPLOAD_FOLDER, f"out_{timestamp}.mp4")
    file.save(in_path)
    try:
        filter_str = "scale=w='trunc(iw*1.2/2)*2':h='trunc(ih*1.2/2)*2':flags=bicubic,unsharp=3:3:0.8:3:3:0.0"
        cmd = [
            "ffmpeg", "-y", "-threads", "1", 
            "-i", in_path, 
            "-vf", filter_str, 
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "26", 
            "-c:a", "aac", out_path
        ]
        subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
        
        if os.path.exists(in_path): os.remove(in_path)
        gc.collect()
        
        if os.path.exists(out_path):
            increment_stats()
            return jsonify({'success': True, 'url': f'/uploads/out_{timestamp}.mp4'})
    except Exception as e:
        logger.error(f"Enhance error: {e}")
    
    if os.path.exists(in_path): os.remove(in_path)
    gc.collect()
    return jsonify({'success': False, 'error': 'فشلت المعالجة بسبب استهلاك الذاكرة.'})

@app.route('/api/web_pay_receipt', methods=['POST'])
def web_pay_receipt():
    plan = request.form.get('plan', 'غير محدد')
    user_info = request.form.get('user_info', '')
    contact = request.form.get('contact', 'غير محدد')
    
    if 'receipt' not in request.files or not user_info:
        return jsonify({'success': False, 'error': 'يرجى إكمال الحقول واختيار الإيصال'})
    
    file = request.files['receipt']
    timestamp = int(time.time())
    receipt_filename = f"receipt_{timestamp}.png"
    receipt_path = os.path.join(RECEIPTS_FOLDER, receipt_filename)
    file.save(receipt_path)

    if "@" in contact:
        email_body = f"مرحباً،\n\nتم استلام إيصال التحويل الخاص بك بنجاح:\n- الباقة: {plan}\n- المعرف: {user_info}\n- التواصل: {contact}\n\nسيتم مراجعة الطلب وتفعيلك فوراً."
        send_email_receipt(contact, "استلام إيصال الاشتراك - منصة VIP", email_body, receipt_path)

    if telegram_app_instance and ADMIN_ID:
        try:
            from telegram import InlineKeyboardButton, InlineKeyboardMarkup
            keyboard = [[
                InlineKeyboardButton("🟢 موافقة وتفعيل VIP", callback_data=f"approve_vip_{user_info}"),
                InlineKeyboardButton("🔴 رفض الطلب", callback_data=f"reject_vip_{user_info}")
            ]]
            caption = (
                f"💳 **إيصال تحويل جديد من الموقع!**\n\n"
                f"📦 **الباقة:** `{plan}`\n"
                f"👤 **المعرف:** `{user_info}`\n"
                f"📱 **التواصل:** `{contact}`\n"
                f"🕒 **التاريخ:** {time.strftime('%Y-%m-%d %H:%M')}"
            )
            
            asyncio.run_coroutine_threadsafe(
                telegram_app_instance.bot.send_photo(
                    chat_id=ADMIN_ID,
                    photo=open(receipt_path, 'rb'),
                    caption=caption,
                    parse_mode="Markdown",
                    reply_markup=InlineKeyboardMarkup(keyboard)
                ),
                telegram_app_instance.loop
            )
            gc.collect()
            return jsonify({'success': True})
        except Exception as e:
            logger.error(f"Error: {e}")
            
    gc.collect()
    return jsonify({'success': False, 'error': 'حدث خطأ أثناء معالجة الإيصال.'})

# =========================================================
# 3. مسار استقبال إشعار الدفع التلقائي (Moyasar Webhook)
# =========================================================
@app.route('/api/payment_webhook/moyasar', methods=['POST'])
def moyasar_webhook():
    try:
        data = request.json or {}
        
        payment_id = data.get('id')
        status = data.get('status')
        metadata = data.get('metadata', {})
        
        telegram_user_id = metadata.get('telegram_user')
        plan_name = metadata.get('plan', 'باقة VIP')

        if status == 'paid' and telegram_user_id:
            target_id = int(telegram_user_id)
            db = load_db()
            
            processed_payments = db.setdefault("processed_payments", [])
            if payment_id in processed_payments:
                return jsonify({'status': 'already_processed'}), 200

            vips = db.setdefault("vips", [])
            if target_id not in vips:
                vips.append(target_id)
            
            processed_payments.append(payment_id)
            save_db(db)

            if telegram_app_instance:
                asyncio.run_coroutine_threadsafe(
                    telegram_app_instance.bot.send_message(
                        chat_id=target_id,
                        text=(
                            f"🎉 **تم تفعيل اشتراكك تلقائياً!**\n\n"
                            f"✅ شكراً لك، تم استلام المبلغ وتفعيل **{plan_name}** بنجاح.\n"
                            f"استمتع الآن بكافة ميزات الـ VIP بدون حدود! 🚀"
                        ),
                        parse_mode="Markdown"
                    ),
                    telegram_app_instance.loop
                )

            if telegram_app_instance and ADMIN_ID:
                asyncio.run_coroutine_threadsafe(
                    telegram_app_instance.bot.send_message(
                        chat_id=ADMIN_ID,
                        text=(
                            f"💰 **عملية شراء جديدة وتفعيل تلقائي!**\n\n"
                            f"👤 العميل: `{target_id}`\n"
                            f"📦 الباقة: `{plan_name}`\n"
                            f"🆔 رقم العملية: `{payment_id}`\n"
                            f"✅ الحالة: مدفوع وتم التفعيل."
                        ),
                        parse_mode="Markdown"
                    ),
                    telegram_app_instance.loop
                )

            gc.collect()
            return jsonify({'status': 'success'}), 200

        return jsonify({'status': 'ignored_or_unpaid'}), 200

    except Exception as e:
        logger.error(f"Webhook error: {e}")
        return jsonify({'status': 'error', 'message': str(e)}), 500

def run_flask():
    port = int(os.environ.get("PORT", 8080))
    app.run(host='0.0.0.0', port=port)

# ==========================================
# 4. أحداث وأوامر بوت تيليجرام
# ==========================================
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, MessageHandler, filters, ContextTypes

async def check_force_sub(user_id: int, context: ContextTypes.DEFAULT_TYPE) -> bool:
    if not FORCE_CHANNEL or user_id == ADMIN_ID:
        return True
    try:
        member = await context.bot.get_chat_member(chat_id=FORCE_CHANNEL, user_id=user_id)
        if member.status in ['creator', 'administrator', 'member']:
            return True
    except Exception:
        return True
    return False

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if is_banned(user_id):
        await update.message.reply_text("❌ حسابك محظور من استخدام البوت.")
        return

    db = load_db()
    if user_id not in db.get("users", []):
        db.setdefault("users", []).append(user_id)
        save_db(db)

    if not await check_force_sub(user_id, context):
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("📢 الاشتراك في القناة", url=f"https://t.me/{FORCE_CHANNEL.replace('@', '')}")]])
        await update.message.reply_text(f"⚠️ **عذراً، يجب عليك الاشتراك في القناة أولاً لاستخدام البوت:**\n{FORCE_CHANNEL}", reply_markup=kb, parse_mode="Markdown")
        return

    vip_str = "🌟 مشترك VIP" if is_vip(user_id) else "👤 حساب مجاني"
    text = (
        f"🇸🇦 **أهلاً بك في البوت والمنصة الملكية**\n\n"
        f"حالة حسابك: **{vip_str}**\n\n"
        f"• أرسل رابط أي مقطع لتنزيله بصيغة (فيديو أو صوت MP3).\n"
        f"• لعرض سكنات فورتنايت: `/myskins`\n"
        f"• لإضافة سكن فورتنايت: `/addskin الاسم | الوسم | رابط_صورة_اختياري`\n"
        f"• لتوليد صورة شبكة للخزانة: `/locker_img`\n"
        f"• للتفعيل عبر كود: `/redeem الكود`\n"
    )
    if user_id == ADMIN_ID:
        text += "\n👑 **أوامر الأدمن:**\n`/stats` - الإحصائيات\n`/broadcast الرسالة` - إذاعة\n`/make_code العدد` - توليد أكواد VIP\n`/ban ID` - حظر\n`/unban ID` - فك حظر"

    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("⭐ تفاصيل الباقات والاشتراكات", callback_data="cmd_vip_info")],
        [InlineKeyboardButton("🚀 فتح موقع التحميل والدفع", url=WEB_SITE_URL)]
    ])
    await update.message.reply_text(text, reply_markup=kb, parse_mode="Markdown")

async def vip_info_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    vip_text = "💳 **للدفع والتفعيل:** افتح رابط الموقع بالأسفل، اختر باقتك وادفع إلكترونياً أو أرفق الإيصال ليتم تفعيلك مباشرة."
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("💳 الانتقال للموقع والدفع", url=WEB_SITE_URL)]])
    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.edit_message_text(vip_text, reply_markup=kb, parse_mode="Markdown")
    else:
        await update.message.reply_text(vip_text, reply_markup=kb, parse_mode="Markdown")

async def user_redeem(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not context.args:
        await update.message.reply_text("⚠️ اكتب الأمر متبوعاً بالكود:\n`/redeem VIP-XXXXXX`", parse_mode="Markdown")
        return
    code = context.args[0].strip()
    db = load_db()
    if code in db.get("codes", []):
        db["codes"].remove(code)
        if user_id not in db.get("vips", []):
            db.setdefault("vips", []).append(user_id)
        save_db(db)
        await update.message.reply_text("🎉 **تم تفعيل اشتراك VIP بحسابك بنجاح!**")
    else:
        await update.message.reply_text("❌ الكود غير صحيح أو مستخدم.")

async def myskins_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if is_banned(user_id):
        return
    if not await check_force_sub(user_id, context):
        await start(update, context)
        return

    db = load_db()
    skins = db.get("fn_skins", [])

    if not skins:
        await update.message.reply_text(
            "🎒 **قائمة سكنات فورتنايت فارغة حالياً.**\n\n"
            "يمكنك إضافة سكن عبر الأمر:\n"
            "`/addskin اسم السكن | الندرة أو الموسم`",
            parse_mode="Markdown"
        )
        return

    lines = [f"🎒 **سكنات فورتنايت المسجلة ({len(skins)}):**\n"]
    for idx, item in enumerate(skins, start=1):
        name = item.get("name", "بدون اسم")
        tag = item.get("tag", "عام")
        lines.append(f"{idx}. **{name}** — `{tag}`")

    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")

async def addskin_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if user_id != ADMIN_ID and not is_vip(user_id):
        await update.message.reply_text("⚠️ هذا الأمر متاح للأدمن أو أعضاء VIP فقط.")
        return

    raw_text = " ".join(context.args).strip()
    if not raw_text:
        await update.message.reply_text(
            "⚠️ **طريقة الاستخدام:**\n"
            "`/addskin Renegade Raider | Season 1 | https://...`",
            parse_mode="Markdown"
        )
        return

    parts = [p.strip() for p in raw_text.split("|")]
    skin_name = parts[0] if len(parts) >= 1 and parts[0] else "ITEM"
    skin_tag = parts[1] if len(parts) >= 2 and parts[1] else "عام"
    image_url = parts[2] if len(parts) >= 3 and parts[2] else ""

    db = load_db()
    skins = db.setdefault("fn_skins", [])
    skins.append({"name": skin_name, "tag": skin_tag, "image_url": image_url})
    save_db(db)

    await update.message.reply_text(
        f"✅ تمت إضافة السكن: **{skin_name}** (`{skin_tag}`)",
        parse_mode="Markdown"
    )

async def locker_img_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if is_banned(user_id):
        return
    if not await check_force_sub(user_id, context):
        await start(update, context)
        return

    db = load_db()
    skins = db.get("fn_skins", [])
    if not skins:
        await update.message.reply_text(
            "⚠️ لا توجد عناصر مسجلة لتوليد الصورة. أضف عناصر أولاً عبر `/addskin`.",
            parse_mode="Markdown"
        )
        return

    msg = await update.message.reply_text("🎨 **جاري توليد صورة الخزانة...**", parse_mode="Markdown")
    try:
        img_stream = await asyncio.to_thread(build_locker_image, skins)
        await context.bot.send_photo(
            chat_id=user_id,
            photo=img_stream,
            caption=f"🎒 **صورة الخزانة ({len(skins)} عنصر)**",
            parse_mode="Markdown"
        )
        await msg.delete()
    except Exception as e:
        logger.error(f"Locker image error: {e}")
        await msg.edit_text("❌ حدث خطأ أثناء توليد أو إرسال صورة الخزانة.")
    gc.collect()

# ==========================================
# 5. لوحة تحكم الأدمن (Admin Commands)
# ==========================================
async def admin_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if user_id != ADMIN_ID: return
    db = load_db()
    total_users = len(db.get("users", []))
    total_vips = len(db.get("vips", []))
    total_codes = len(db.get("codes", []))
    downloads = get_stats_count()
    
    msg = (
        f"📊 **إحصائيات البوت والمنصة:**\n\n"
        f"👤 إجمالي المستخدمين: `{total_users}`\n"
        f"🌟 إجمالي مشتركي VIP: `{total_vips}`\n"
        f"🔑 الأكواد المتاحة: `{total_codes}`\n"
        f"📥 إجمالي التحميلات: `{downloads}`"
    )
    await update.message.reply_text(msg, parse_mode="Markdown")

async def admin_broadcast(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if user_id != ADMIN_ID: return
    if not context.args and not update.message.reply_to_message:
        await update.message.reply_text("⚠️ **الاستخدام:**\n`/broadcast نص الرسالة` أو قم بالرد على رسالة/صورة.")
        return

    db = load_db()
    users = db.get("users", [])
    success, failed = 0, 0
    msg = await update.message.reply_text(f"⏳ جاري الإذاعة لـ {len(users)} مستخدم...")

    for uid in users:
        try:
            if update.message.reply_to_message:
                await update.message.reply_to_message.copy(chat_id=uid)
            else:
                text = " ".join(context.args)
                await context.bot.send_message(chat_id=uid, text=text, parse_mode="Markdown")
            success += 1
            await asyncio.sleep(0.05)
        except Exception:
            failed += 1

    await msg.edit_text(f"✅ **تمت الإذاعة بنجاح!**\n\n🟢 نجاح: `{success}`\n🔴 فشل: `{failed}`", parse_mode="Markdown")

async def admin_make_code(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if user_id != ADMIN_ID: return
    count = int(context.args[0]) if context.args and context.args[0].isdigit() else 1
    
    db = load_db()
    new_codes = []
    for _ in range(count):
        code = f"VIP-{''.join(random.choices(string.ascii_uppercase + string.digits, k=8))}"
        db.setdefault("codes", []).append(code)
        new_codes.append(code)
    save_db(db)

    codes_text = "\n".join([f"`{c}`" for c in new_codes])
    await update.message.reply_text(f"🎟️ **تم إنشاء {count} كود VIP بنجاح:**\n\n{codes_text}", parse_mode="Markdown")

async def admin_ban_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID: return
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("⚠️ اكتب الأمر متبوعاً بأيدي المستخدم:\n`/ban 123456789`", parse_mode="Markdown")
        return
    target_id = int(context.args[0])
    db = load_db()
    if target_id not in db.setdefault("banned", []):
        db["banned"].append(target_id)
        save_db(db)
        await update.message.reply_text(f"🚫 تم حظر المستخدم `{target_id}` بنجاح.", parse_mode="Markdown")

async def admin_unban_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID: return
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("⚠️ اكتب الأمر متبوعاً بأيدي المستخدم:\n`/unban 123456789`", parse_mode="Markdown")
        return
    target_id = int(context.args[0])
    db = load_db()
    if target_id in db.get("banned", []):
        db["banned"].remove(target_id)
        save_db(db)
        await update.message.reply_text(f"✅ تم فك حظر المستخدم `{target_id}`.", parse_mode="Markdown")

# ==========================================
# 6. معالجة التحميل واختيار الصيغ (فيديو / MP3)
# ==========================================
async def handle_media_or_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if is_banned(user_id): return
    if not await check_force_sub(user_id, context):
        await start(update, context)
        return

    text = update.message.text or ""
    if text.startswith("http"):
        context.user_data['pending_url'] = text
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("🎬 تحميل فيديو HD", callback_data="dl_format_video")],
            [InlineKeyboardButton("🎵 استخراج صوت MP3", callback_data="dl_format_audio")]
        ])
        await update.message.reply_text("📌 **اختر صيغة التحميل المطلوبة:**", reply_markup=kb, parse_mode="Markdown")
    else:
        await start(update, context)

async def download_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    data = query.data
    user_id = query.from_user.id
    await query.answer()

    if data in ["dl_format_video", "dl_format_audio"]:
        url = context.user_data.get('pending_url')
        if not url:
            await query.edit_message_text("❌ انتهت الجلسة، أرسل الرابط مرة أخرى.")
            return

        await query.edit_message_text("⚡ **جاري المعالجة والتحميل...**", parse_mode="Markdown")
        timestamp = int(time.time())

        try:
            if data == "dl_format_video":
                out_path = os.path.join(UPLOAD_FOLDER, f"dl_{timestamp}.mp4")
                ydl_opts = {
                    'format': 'best[filesize<40M]/best',
                    'outtmpl': out_path,
                    'quiet': True
                }
                with yt_dlp.YoutubeDL(ydl_opts) as ydl: ydl.download([url])
                
                increment_stats()
                with open(out_path, 'rb') as vf:
                    await context.bot.send_video(chat_id=user_id, video=vf, caption="✅ **تم التحميل بنجاح!**", parse_mode="Markdown")
                if os.path.exists(out_path): os.remove(out_path)

            elif data == "dl_format_audio":
                out_path = os.path.join(UPLOAD_FOLDER, f"dl_{timestamp}")
                ydl_opts = {
                    'format': 'bestaudio/best',
                    'outtmpl': out_path,
                    'postprocessors': [{
                        'key': 'FFmpegExtractAudio',
                        'preferredcodec': 'mp3',
                        'preferredquality': '192',
                    }],
                    'quiet': True
                }
                with yt_dlp.YoutubeDL(ydl_opts) as ydl: ydl.download([url])
                final_mp3 = f"{out_path}.mp3"
                
                increment_stats()
                with open(final_mp3, 'rb') as af:
                    await context.bot.send_audio(chat_id=user_id, audio=af, caption="✅ **تم استخراج الصوت MP3 بنجاح!**", parse_mode="Markdown")
                if os.path.exists(final_mp3): os.remove(final_mp3)

            await query.delete_message()
        except Exception as e:
            logger.error(f"Download Error: {e}")
            await query.edit_message_text("❌ تعذر تنزيل هذا الرابط أو حجم الملف كبير جداً.")
        
        gc.collect()

async def admin_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    data = query.data
    await query.answer()

    if data.startswith("approve_vip_"):
        user_info = data.replace("approve_vip_", "")
        db = load_db()
        try:
            target_id = int(user_info)
            if target_id not in db.get("vips", []):
                db.setdefault("vips", []).append(target_id)
                save_db(db)
            try:
                await context.bot.send_message(chat_id=target_id, text="🎉 **تم تفعيل اشتراك VIP بحسابك بنجاح!**")
            except Exception: pass
        except ValueError: pass
        await query.edit_message_caption(caption=query.message.caption + "\n\n🟢 **تم التفعيل بنجاح!**")
    elif data.startswith("reject_vip_"):
        await query.edit_message_caption(caption=query.message.caption + "\n\n🔴 **تم رفض الطلب.**")

# ==========================================
# 7. بداية التشغيل الرئيسي
# ==========================================
def main():
    global telegram_app_instance
    t = Thread(target=run_flask)
    t.daemon = True
    t.start()

    if not TOKEN: raise ValueError("TELEGRAM_BOT_TOKEN غير مسجل!")

    bot_app = Application.builder().token(TOKEN).build()
    telegram_app_instance = bot_app

    # أوامر المستخدم العام
    bot_app.add_handler(CommandHandler("start", start))
    bot_app.add_handler(CommandHandler("vip", vip_info_command))
    bot_app.add_handler(CommandHandler("redeem", user_redeem))
    bot_app.add_handler(CommandHandler("myskins", myskins_command))
    bot_app.add_handler(CommandHandler("addskin", addskin_command))
    bot_app.add_handler(CommandHandler("locker_img", locker_img_command))
    
    # أوامر لوحة تحكم الأدمن
    bot_app.add_handler(CommandHandler("stats", admin_stats))
    bot_app.add_handler(CommandHandler("broadcast", admin_broadcast))
    bot_app.add_handler(CommandHandler("make_code", admin_make_code))
    bot_app.add_handler(CommandHandler("ban", admin_ban_user))
    bot_app.add_handler(CommandHandler("unban", admin_unban_user))

    # معالجات الأزرار والروابط
    bot_app.add_handler(CallbackQueryHandler(download_callback_handler, pattern="^dl_format_"))
    bot_app.add_handler(CallbackQueryHandler(admin_callback_handler, pattern="^(approve_vip_|reject_vip_)"))
    bot_app.add_handler(CallbackQueryHandler(vip_info_command, pattern="^cmd_vip_info$"))
    bot_app.add_handler(MessageHandler(filters.TEXT & (~filters.COMMAND), handle_media_or_text))

    print("🤖 السيرفر والموقع والبوت ولوحة التحكم والـ Webhook يعملون بنجاح...")
    bot_app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
