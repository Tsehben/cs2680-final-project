# Poster

- `poster.html`: editable source (HTML and CSS, no external assets). One landscape page, 36 × 24 in.
- `poster.pdf`: rendered output, one page, 2592 × 1728 PDF points.
- `poster-preview.png`: full-page preview rasterized from the PDF (2592 × 1728 px).

Every number comes from [../PILOT_RESULTS.md](../PILOT_RESULTS.md). Evidence excerpts are verbatim; `[…]` marks removed text. The patch side of the central figure uses solid borders and the test side dashed ones, so the figure still reads in grayscale.

## Re-render after editing

From this folder, on macOS with Google Chrome installed:

```sh
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless=new --disable-gpu \
  --no-pdf-header-footer --print-to-pdf="$PWD/poster.pdf" "file://$PWD/poster.html"
sips -s format png poster.pdf --out poster-preview.png
```

The page size comes from `@page { size: 36in 24in }` and the `body` width and height in the source. Change them together.
