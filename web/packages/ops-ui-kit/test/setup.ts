import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

/**
 * 新しい Node.js は、グローバルの localStorage（--localstorage-file 未指定では中身が空のオブジェクト）で
 * jsdom の localStorage を隠し、clear などが undefined になる。その場合だけ、メモリ上の Storage に差し替える。
 */
function createMemoryStorage(): Storage {
  const data = new Map<string, string>();
  return {
    get length() {
      return data.size;
    },
    clear: () => data.clear(),
    getItem: (key: string) => data.get(String(key)) ?? null,
    key: (index: number) => Array.from(data.keys())[index] ?? null,
    removeItem: (key: string) => {
      data.delete(String(key));
    },
    setItem: (key: string, value: string) => {
      data.set(String(key), String(value));
    },
  };
}

if (typeof window.localStorage?.clear !== "function") {
  Object.defineProperty(window, "localStorage", { value: createMemoryStorage(), configurable: true });
}

afterEach(() => {
  cleanup();
});
