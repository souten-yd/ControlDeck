

def dg_words(pdf_path, page):
    """ページの語（文字層。OCR はしない）。行数の照合用。"""
    from app.knowledge.reader import digitize

    return digitize.page_words(pdf_path, page, ocr=False)[0]
