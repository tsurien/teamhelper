import { MAX_PHOTOS } from "./format";

export const IMAGE_TYPES = ["image/jpeg", "image/png", "image/webp"];
const LIMIT = 9 * 1024 * 1024; // 서버는 장당 10MB까지 받는다
export const MAX_SIDE = 2048; // 서버가 저장하는 크기와 같다

/** 고른 사진이 올릴 수 있는 것인지. 문제가 있으면 안내 문구를 준다 (FR-035) */
export function checkPhotos(files: File[]) {
  if (files.length > MAX_PHOTOS) return `사진은 한 번에 ${MAX_PHOTOS}장까지 올릴 수 있어요. ${files.length}장을 골랐으니 나눠서 보내주세요.`;
  if (files.some((f) => !IMAGE_TYPES.includes(f.type))) return "JPEG, PNG, WEBP 사진만 올릴 수 있어요.";
  return "";
}

/** 긴 변을 MAX_SIDE로 줄여 캔버스에 그린다. 촬영 방향은 바로 세운다. */
export async function drawToCanvas(file: Blob) {
  const image = await createImageBitmap(file, { imageOrientation: "from-image" });
  const scale = Math.min(1, MAX_SIDE / Math.max(image.width, image.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(image.width * scale);
  canvas.height = Math.round(image.height * scale);
  canvas.getContext("2d")?.drawImage(image, 0, 0, canvas.width, canvas.height);
  image.close();
  return canvas;
}

export function toJpeg(canvas: HTMLCanvasElement) {
  return new Promise<Blob>((resolve, reject) =>
    canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error("이미지를 만들지 못했어요."))), "image/jpeg", 0.9),
  );
}

/** 촬영일 정보가 남도록 원본을 그대로 보내고, 너무 큰 사진만 줄인다. */
export async function fitPhoto(file: File) {
  return file.size <= LIMIT ? file : await toJpeg(await drawToCanvas(file));
}
