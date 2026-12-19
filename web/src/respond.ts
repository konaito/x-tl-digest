import type { JSX } from "void/jsx/jsx-runtime";

const PAGE_CACHE = "public, max-age=60";

export async function htmlResponse(element: JSX.Element, status = 200): Promise<Response> {
  const body = `<!DOCTYPE html>${await element.toString()}`;
  return new Response(body, {
    status,
    headers: { "content-type": "text/html; charset=utf-8", "cache-control": PAGE_CACHE },
  });
}

export function textResponse(body: string, contentType: string, status = 200): Response {
  return new Response(body, {
    status,
    headers: { "content-type": `${contentType}; charset=utf-8`, "cache-control": PAGE_CACHE },
  });
}
