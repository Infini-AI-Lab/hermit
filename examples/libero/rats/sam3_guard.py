"""RATs' SAM3 server (rats.serving.launch_sam3_server) with the images it decodes limited to PNG of at most MAX_PIXELS.

RATs' programs reach SAM3's port from the RATs actor's sandbox, and the server runs outside it, as the user who
started serve.sh. SAM3's decode_image opens an image of any format Pillow knows (`Image.open` with no formats), and
Pillow opens an EPS image by running Ghostscript on the request's bytes in the server's process (EpsImagePlugin),
where a PostScript program of the request's runs, or loops and holds the server's event loop for every row. RATs'
own clients send PNG (rats/integrations/vision/sam3.py, the camera images: 512 x 512 and 800 x 800), which decodes as
before; any other format, and a PNG of more than MAX_PIXELS, is refused as SAM3 refuses an image it cannot decode
(HTTP 400), and the server serves on. Nothing else of SAM3 changes.

serve.sh starts SAM3 through this file, with RATs' venv in RATs' checkout:

    python -c "import runpy; runpy.run_path('<this file>')['serve'](device='cuda', port=8114, host='127.0.0.1')"
"""
from __future__ import annotations

MAX_PIXELS = 4096 * 4096


def png_only(server) -> None:
    """`server.decode_image` (launch_sam3_server's, which its handlers look up per request) opening PNG only, as its
    own otherwise: base64, then RGB, an HTTP 400 for an image it refuses."""
    import base64
    import io
    from fastapi import HTTPException
    from PIL import Image

    def decode_image(base64_str: str):
        try:
            image = Image.open(io.BytesIO(base64.b64decode(base64_str)), formats=["PNG"])
            if image.width * image.height > MAX_PIXELS:
                raise ValueError(f"{image.width} x {image.height} pixels, past {MAX_PIXELS}")
            return image.convert("RGB")
        except Exception as e:                           # noqa: BLE001 - as SAM3's own decoder answers
            raise HTTPException(status_code=400, detail=f"Invalid image data: {e}")

    server.decode_image = decode_image


def serve(**kwargs) -> None:
    """RATs' SAM3 server (its main, with these arguments) with its decoder limited."""
    from rats.serving import launch_sam3_server
    png_only(launch_sam3_server)
    launch_sam3_server.main(**kwargs)
