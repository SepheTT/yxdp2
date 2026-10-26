// Intranet deployments are served over plain http on an IP, which is NOT a
// secure context; there `crypto.randomUUID` is undefined and every caller throws
// (39 call sites, e.g. authoring draft save). The authoring page swallowed that
// exception into a generic "操作未完成" banner, so the buttons looked dead while
// no request was ever sent. getRandomValues is available outside secure
// contexts, so derive an RFC 4122 v4 UUID from it.

if (typeof crypto !== "undefined" && typeof crypto.randomUUID !== "function") {
  Object.defineProperty(crypto, "randomUUID", {
    configurable: true,
    writable: true,
    value: () => {
      const bytes = new Uint8Array(16);
      crypto.getRandomValues(bytes);
      bytes[6] = (bytes[6] & 0x0f) | 0x40; // version 4
      bytes[8] = (bytes[8] & 0x3f) | 0x80; // variant 10
      const hex = Array.from(bytes, byte => byte.toString(16).padStart(2, "0")).join("");
      return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
    },
  });
}

export {};
