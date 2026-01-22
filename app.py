from flask import Flask, render_template, request, send_file
import fitz  # PyMuPDF
from ebooklib import epub
import os
import uuid
import re
import time
import threading

app = Flask(__name__)

# Dosya boyutu limiti (Render / prod için güvenli)
app.config["MAX_CONTENT_LENGTH"] = 30 * 1024 * 1024  # 30 MB

UPLOAD_FOLDER = "uploads"
OUTPUT_FOLDER = "outputs"

os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(OUTPUT_FOLDER, exist_ok=True)

# --------------------------------
# CHAPTER ALGILAMA
# --------------------------------
def is_chapter_title(text: str) -> bool:
    text = text.strip()

    if len(text) < 3 or len(text) > 80:
        return False

    if re.match(r"^(chapter|bölüm)\s+[\w\d]+", text, re.IGNORECASE):
        return True

    if text.isupper() and len(text.split()) <= 6:
        return True

    return False


# --------------------------------
# PARAGRAF NORMALİZASYONU
# --------------------------------
def normalize_paragraphs(lines):
    paragraphs = []
    buffer = ""

    for line in lines:
        line = line.strip()

        if not line:
            if buffer:
                paragraphs.append(buffer.strip())
                buffer = ""
            continue

        if buffer:
            buffer += " " + line
        else:
            buffer = line

        if buffer.endswith((".", "?", "!", "”", "\"")):
            paragraphs.append(buffer.strip())
            buffer = ""

    if buffer:
        paragraphs.append(buffer.strip())

    return paragraphs


# --------------------------------
# PDF → EPUB (CSS DAHİL)
# --------------------------------
def pdf_to_epub(pdf_path, epub_path, title, author, cover_path=None):
    pdf = fitz.open(pdf_path)
    book = epub.EpubBook()

    book.set_identifier(str(uuid.uuid4()))
    book.set_title(title)
    book.add_author(author)
    book.set_language("en")

    # ---- EPUB CSS ----
    style = """
    body {
        font-family: serif;
        line-height: 1.6;
        text-align: justify;
        margin: 0;
        padding: 0;
    }
    p {
        text-indent: 1.5em;
        margin-top: 0;
        margin-bottom: 1em;
    }
    h1 {
        text-align: center;
        margin-top: 2em;
        margin-bottom: 1.5em;
        font-size: 1.4em;
    }
    img {
        display: block;
        margin: 1em auto;
        max-width: 100%;
    }
    """

    css_item = epub.EpubItem(
        uid="style_nav",
        file_name="style/style.css",
        media_type="text/css",
        content=style
    )
    book.add_item(css_item)

    if cover_path:
        with open(cover_path, "rb") as f:
            book.set_cover("cover.jpg", f.read())

    chapters = []
    current_title = "Introduction"
    current_html = ""
    chapter_index = 1
    img_counter = 0

    for page in pdf:
        raw_lines = page.get_text("text").splitlines()
        paragraphs = normalize_paragraphs(raw_lines)

        # ---- GÖRSELLER ----
        image_list = page.get_images(full=True)
        images_html = ""

        for img in image_list:
            xref = img[0]
            base_image = pdf.extract_image(xref)
            image_bytes = base_image["image"]
            image_ext = base_image["ext"]

            img_name = f"image_{img_counter}.{image_ext}"
            img_counter += 1

            epub_img = epub.EpubItem(
                uid=img_name,
                file_name=f"images/{img_name}",
                media_type=f"image/{image_ext}",
                content=image_bytes
            )

            book.add_item(epub_img)
            images_html += f'<img src="images/{img_name}" /><br/>'

        for para in paragraphs:
            if is_chapter_title(para):
                if current_html.strip():
                    chapter = epub.EpubHtml(
                        title=current_title,
                        file_name=f"chapter_{chapter_index}.xhtml",
                        lang="en"
                    )
                    chapter.add_item(css_item)
                    chapter.content = f"<h1>{current_title}</h1>{current_html}"
                    book.add_item(chapter)
                    chapters.append(chapter)
                    chapter_index += 1

                current_title = para
                current_html = ""
            else:
                current_html += f"<p>{para}</p>"

        current_html += images_html

    if current_html.strip():
        chapter = epub.EpubHtml(
            title=current_title,
            file_name=f"chapter_{chapter_index}.xhtml",
            lang="en"
        )
        chapter.add_item(css_item)
        chapter.content = f"<h1>{current_title}</h1>{current_html}"
        book.add_item(chapter)
        chapters.append(chapter)

    book.toc = chapters
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav"] + chapters

    epub.write_epub(epub_path, book)


# --------------------------------
# ARKA PLAN DOSYA TEMİZLEME
# --------------------------------
def safe_delete(path, delay=120):
    try:
        time.sleep(delay)
        if path and os.path.exists(path):
            os.remove(path)
    except Exception as e:
        print("Silme hatası:", e)


# --------------------------------
# ROUTES
# --------------------------------
@app.route("/", methods=["GET", "POST"])
def index():
    if request.method == "POST":
        pdf = request.files["pdf"]
        cover = request.files.get("cover")

        title = request.form["title"]
        author = request.form["author"]

        pdf_path = os.path.join(UPLOAD_FOLDER, f"{uuid.uuid4()}.pdf")
        pdf.save(pdf_path)

        cover_path = None
        if cover and cover.filename:
            cover_path = os.path.join(UPLOAD_FOLDER, f"{uuid.uuid4()}.jpg")
            cover.save(cover_path)

        file_id = str(uuid.uuid4())
        epub_path = os.path.join(OUTPUT_FOLDER, f"{file_id}.epub")

        pdf_to_epub(pdf_path, epub_path, title, author, cover_path)

        threading.Thread(target=safe_delete, args=(pdf_path,)).start()
        threading.Thread(target=safe_delete, args=(epub_path,)).start()
        if cover_path:
            threading.Thread(target=safe_delete, args=(cover_path,)).start()

        return render_template("download.html", file_id=file_id)

    return render_template("index.html")


@app.route("/download/<file_id>")
def download_file(file_id):
    path = os.path.join(OUTPUT_FOLDER, f"{file_id}.epub")
    return send_file(path, as_attachment=True)


# --------------------------------
# RUN (LOCAL + PROD UYUMLU)
# --------------------------------
if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)



