// Converts an image Blob (commonly webp, since many sites serve webp by
// default) to PNG via canvas, so buyers who want universally-compatible
// files don't need a separate tool. Runs in the side panel document (DOM
// canvas, not OffscreenCanvas — this file is only loaded by gallery.html).

function pcHubConvertImageToPng(blob) {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(blob);
    const img = new Image();
    img.onload = () => {
      try {
        const canvas = document.createElement("canvas");
        canvas.width = img.naturalWidth;
        canvas.height = img.naturalHeight;
        const ctx = canvas.getContext("2d");
        ctx.drawImage(img, 0, 0);
        canvas.toBlob((pngBlob) => {
          URL.revokeObjectURL(url);
          if (pngBlob) resolve(pngBlob);
          else reject(new Error("canvas toBlob returned null"));
        }, "image/png");
      } catch (e) {
        URL.revokeObjectURL(url);
        reject(e);
      }
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      reject(new Error("image failed to decode"));
    };
    img.src = url;
  });
}
