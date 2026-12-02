import io, os, csv, json
ALLOWED = {".pdf", ".docx", ".txt", ".csv", ".xlsx", ".md", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".json", ".py", ".js", ".ts", ".java", ".kt", ".html", ".css", ".cpp", ".c", ".h", ".sql", ".sh", ".yml", ".yaml", ".toml", ".xml", ".rs", ".go", ".rb", ".php", ".tsx", ".jsx"}
IMG = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
MAX_BYTES = 25 * 1024 * 1024

def parse(name, data):
    """Returns dict(kind, text, meta). Raises ValueError for unsupported/corrupt files."""
    ext = os.path.splitext(name.lower())[1]
    if ext not in ALLOWED: raise ValueError(f"File type '{ext or 'none'}' not supported")
    if len(data) > MAX_BYTES: raise ValueError("File exceeds 25 MB")
    meta = {}
    try:
        if ext == ".pdf":
            from pypdf import PdfReader
            r = PdfReader(io.BytesIO(data)); pages = []
            for i, pg in enumerate(r.pages): pages.append(f"[page {i+1}]\n" + (pg.extract_text() or ""))
            text = "\n\n".join(pages); meta = {"pages": len(r.pages)}
            if len(text.strip()) < 20 * max(1, len(r.pages)): meta["warning"] = "Little extractable text (scanned PDF?). OCR not applied."
            return {"kind": "pdf", "text": text, "meta": meta}
        if ext == ".docx":
            import docx
            d = docx.Document(io.BytesIO(data)); parts = [p.text for p in d.paragraphs]
            for t in d.tables:
                for row in t.rows: parts.append(" | ".join(c.text for c in row.cells))
            return {"kind": "docx", "text": "\n".join(parts), "meta": {"paragraphs": len(d.paragraphs), "tables": len(d.tables)}}
        if ext in (".csv", ".xlsx"):
            import pandas as pd
            sheets = {"data": pd.read_csv(io.BytesIO(data))} if ext == ".csv" else pd.read_excel(io.BytesIO(data), sheet_name=None)
            out, schema = [], {}
            for sn, df in sheets.items():
                schema[sn] = {"rows": int(len(df)), "columns": [str(c) for c in df.columns], "dtypes": {str(c): str(t) for c, t in df.dtypes.items()}}
                out.append(f"## Sheet: {sn} ({len(df)} rows x {len(df.columns)} cols)\nColumns: {', '.join(map(str, df.columns))}\n\nSummary statistics:\n{df.describe(include='all').T.head(40).to_string()}\n\nRows:\n{df.head(2000).to_csv(index=False)}")
            return {"kind": "spreadsheet", "text": "\n\n".join(out), "meta": {"sheets": schema}}
        if ext in IMG:
            from PIL import Image
            im = Image.open(io.BytesIO(data)); meta = {"width": im.size[0], "height": im.size[1], "format": im.format}
            ocr = ""
            try:
                import pytesseract; ocr = pytesseract.image_to_string(im.convert("RGB")).strip()
            except Exception as e: meta["ocr_error"] = str(e)[:100]
            meta["ocr"] = bool(ocr)
            return {"kind": "image", "text": f"[Image {meta['width']}x{meta['height']}. OCR text:]\n{ocr}" if ocr else f"[Image {meta['width']}x{meta['height']}, no text detected by OCR]", "meta": meta}
        text = data.decode("utf-8", errors="replace")
        if "\x00" in text[:2000]: raise ValueError("Binary content detected")
        return {"kind": "code" if ext not in (".txt", ".md") else ("markdown" if ext == ".md" else "text"), "text": text, "meta": {"lines": text.count("\n") + 1}}
    except ValueError: raise
    except Exception as e: raise ValueError(f"Could not parse {name}: {type(e).__name__}: {str(e)[:150]}")

def analyze_table(data, name, code_expr):
    pass
