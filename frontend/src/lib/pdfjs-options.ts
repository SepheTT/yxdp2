const basePath = (process.env.NEXT_PUBLIC_BASE_PATH ?? "").replace(/\/$/, "");

// The build copies these from the same installed pdfjs-dist as the worker.
export const pdfDocumentOptions = {
  cMapUrl: `${basePath}/pdfjs/cmaps/`,
  cMapPacked: true,
};
