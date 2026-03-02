#!/usr/bin/env python3
"""
Test script for PyMuPDF (fitz) on qa.pdf
Tests: open PDF, extract images, find tables, get image bounding boxes
"""

import fitz
import sys

PDF_PATH = "/Users/hajiokada/Documents/Coding/USMLE/qa/qa.pdf"

def separator(title):
    print(f"\n{'='*70}")
    print(f"  {title}")
    print(f"{'='*70}\n")

# -- 1. Open the PDF and get basic info --

separator("1. OPEN PDF AND BASIC INFO")

try:
    doc = fitz.open(PDF_PATH)
    print(f"Successfully opened: {PDF_PATH}")
    print(f"Number of pages: {len(doc)}")
    print(f"Metadata title: {doc.metadata.get('title', '(none)')}")
    print(f"Metadata author: {doc.metadata.get('author', '(none)')}")
    print(f"PDF version: {doc.metadata.get('format', '(none)')}")
except Exception as e:
    print(f"FAILED to open PDF: {e}")
    sys.exit(1)

# -- 2. Extract images from pages 3-15 (Chapter 1 Behavioral Science) --

separator("2. IMAGE EXTRACTION (Pages 3-15)")

for page_num in range(2, min(15, len(doc))):
    page = doc[page_num]
    images = page.get_images(full=True)
    if images:
        print(f"Page {page_num + 1}: Found {len(images)} image(s)")
        for i, img in enumerate(images):
            xref = img[0]
            width = img[2]
            height = img[3]
            colorspace = img[5]
            bpc = img[4]  # bits per component
            print(f"  Image {i+1}: xref={xref}, size={width}x{height}, "
                  f"colorspace={colorspace}, bpc={bpc}")
            # Try to extract the image bytes
            try:
                base_image = doc.extract_image(xref)
                img_bytes = base_image["image"]
                img_ext = base_image["ext"]
                print(f"    -> Extracted: {len(img_bytes)} bytes, format={img_ext}")
            except Exception as e:
                print(f"    -> Extraction error: {e}")
    else:
        text_snippet = page.get_text()[:80].replace('\n', ' ').strip()
        print(f"Page {page_num + 1}: No images. Text starts: \"{text_snippet}...\"")

# -- 3. Find tables on pages 3-10 --

separator("3. TABLE DETECTION (Pages 3-10)")

for page_num in range(2, min(10, len(doc))):
    page = doc[page_num]
    try:
        tables = page.find_tables()
        if tables and len(tables.tables) > 0:
            print(f"Page {page_num + 1}: Found {len(tables.tables)} table(s)")
            for t_idx, table in enumerate(tables.tables):
                print(f"\n  Table {t_idx + 1}:")
                print(f"    Bounding box: {table.bbox}")
                print(f"    Rows: {table.row_count}, Cols: {table.col_count}")
                data = table.extract()
                print(f"    Data ({len(data)} rows):")
                for row_idx, row in enumerate(data):
                    display_row = []
                    for cell in row:
                        if cell is None:
                            display_row.append("(None)")
                        elif len(str(cell)) > 50:
                            display_row.append(str(cell)[:50] + "...")
                        else:
                            display_row.append(str(cell))
                    print(f"      Row {row_idx}: {display_row}")
                    if row_idx >= 10:
                        print(f"      ... (truncated, {len(data)} total rows)")
                        break
        else:
            print(f"Page {page_num + 1}: No tables found")
    except Exception as e:
        print(f"Page {page_num + 1}: Table detection error: {e}")

# -- 4. Image position info (bounding boxes) --

separator("4. IMAGE POSITION / BOUNDING BOXES")

pages_with_images = []
for page_num in range(2, min(20, len(doc))):
    page = doc[page_num]
    images = page.get_images(full=True)
    if images:
        pages_with_images.append(page_num)
    if len(pages_with_images) >= 3:
        break

if not pages_with_images:
    print("No pages with images found in the scanned range.")
else:
    for page_num in pages_with_images:
        page = doc[page_num]
        print(f"\nPage {page_num + 1} (page size: {page.rect.width:.1f} x {page.rect.height:.1f}):")

        image_info_list = page.get_image_info(xrefs=True)
        if image_info_list:
            print(f"  get_image_info() returned {len(image_info_list)} image(s):")
            for i, info in enumerate(image_info_list):
                bbox = info.get("bbox", None)
                xref = info.get("xref", None)
                width = info.get("width", "?")
                height = info.get("height", "?")
                transform = info.get("transform", None)
                print(f"  Image {i+1}:")
                print(f"    xref: {xref}")
                print(f"    native size: {width} x {height}")
                print(f"    bbox (on page): {tuple(round(v, 2) for v in bbox) if bbox else 'N/A'}")
                if bbox:
                    bw = bbox[2] - bbox[0]
                    bh = bbox[3] - bbox[1]
                    print(f"    rendered size on page: {bw:.2f} x {bh:.2f} pts")
                if transform:
                    print(f"    transform matrix: {transform}")
        else:
            print("  get_image_info() returned no results (unexpected).")

# -- Summary --

separator("SUMMARY")

total_images = 0
total_pages_with_images = 0
for page_num in range(len(doc)):
    imgs = doc[page_num].get_images(full=True)
    if imgs:
        total_images += len(imgs)
        total_pages_with_images += 1

print(f"Total pages in PDF: {len(doc)}")
print(f"Pages with images: {total_pages_with_images}")
print(f"Total images across all pages: {total_images}")

doc.close()
print("\nAll tests completed successfully.")
