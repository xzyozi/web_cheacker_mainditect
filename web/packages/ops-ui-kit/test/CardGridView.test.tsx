import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { CardGridView } from "../src/components/CardGridView.js";

interface Item {
  id: string;
  name: string;
  kind: string;
}

const ITEMS: Item[] = [
  { id: "a", name: "alpha.example.com", kind: "plane" },
  { id: "b", name: "beta.example.com", kind: "news" },
  { id: "c", name: "gamma.example.com", kind: "news" },
];

function renderGrid(props: Partial<Parameters<typeof CardGridView<Item>>[0]> = {}) {
  return render(
    <CardGridView<Item>
      items={ITEMS}
      getKey={(item) => item.id}
      getSearchText={(item) => `${item.name} ${item.kind}`}
      getCard={(item) => ({ title: item.name, subtitle: `id=${item.id}`, chips: [item.kind] })}
      renderDetail={(item, close) => (
        <div>
          <p>詳細: {item.name}</p>
          <button type="button" onClick={close}>
            内側で閉じる
          </button>
        </div>
      )}
      {...props}
    />,
  );
}

describe("CardGridView", () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  it("全件をカードで表示し、列数とカード最小幅をCSS変数で渡す", () => {
    renderGrid({ columns: 4, minCardWidth: 200 });
    const list = screen.getByRole("list");
    expect(within(list).getAllByRole("listitem")).toHaveLength(3);
    expect(list.style.getPropertyValue("--ops-cg-cols")).toBe("4");
    expect(list.style.getPropertyValue("--ops-cg-min")).toBe("200px");
    expect(screen.getByText("3 / 3 件")).toBeInTheDocument();
    // 画像なしカードはタイトル頭文字のプレースホルダを 16:9 メディア枠に出し、情報は下部本体に表示する
    const firstCard = screen.getByRole("button", { name: "alpha.example.com" });
    const mediaBox = firstCard.querySelector(".ops-cg-media") as HTMLElement;
    const bodyBox = firstCard.querySelector(".ops-cg-body") as HTMLElement;
    expect(mediaBox.style.aspectRatio).toBe("16 / 9");
    expect(within(mediaBox).getByText("A")).toBeInTheDocument();
    expect(within(bodyBox).getByText("alpha.example.com")).toBeInTheDocument();
    expect(within(bodyBox).getByText("plane")).toBeInTheDocument();
  });

  it("キーワードで絞り込み、0件なら空メッセージを出す", () => {
    renderGrid({ emptyMessage: "該当なし" });
    fireEvent.change(screen.getByLabelText("検索"), { target: { value: "news" } });
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
    expect(screen.getByText("2 / 3 件")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("検索"), { target: { value: "zzz" } });
    expect(screen.getByText("該当なし")).toBeInTheDocument();
  });

  it("検索パネルを最小化すると入力欄と追加UIが隠れ、絞り込み条件と解除ボタンだけ残る", () => {
    renderGrid({ panelTitle: "検索", panelExtra: <input aria-label="追加欄" />, collapseStorageKey: "test.collapse" });
    fireEvent.change(screen.getByLabelText("検索"), { target: { value: "beta" } });

    const toggle = screen.getByRole("button", { name: "検索を最小化" });
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(toggle);

    expect(screen.queryByLabelText("検索")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("追加欄")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "検索を開く" })).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByText(/絞り込み中: beta/)).toBeInTheDocument();
    expect(window.localStorage.getItem("test.collapse")).toBe("1");

    fireEvent.click(screen.getByRole("button", { name: "解除" }));
    expect(screen.getAllByRole("listitem")).toHaveLength(3);
  });

  it("保存済みの最小化状態を復元する", () => {
    window.localStorage.setItem("test.collapse", "1");
    renderGrid({ collapseStorageKey: "test.collapse" });
    expect(screen.queryByLabelText("検索")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "検索を開く" })).toBeInTheDocument();
  });

  it("カードクリックで詳細ドロワーを開き、Esc・閉じるボタン・背景クリックで閉じる", () => {
    renderGrid();
    const card = screen.getByRole("button", { name: "beta.example.com" });
    fireEvent.click(card);

    const dialog = screen.getByRole("dialog", { name: "beta.example.com" });
    expect(within(dialog).getByText("詳細: beta.example.com")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "閉じる" })).toHaveFocus();

    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(card).toHaveFocus();

    fireEvent.click(card);
    fireEvent.click(screen.getByRole("button", { name: "内側で閉じる" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    fireEvent.click(card);
    fireEvent.click(screen.getByRole("dialog").parentElement as HTMLElement);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("詳細の上に別モーダルがある間は Esc で詳細を閉じない", () => {
    renderGrid();
    fireEvent.click(screen.getByRole("button", { name: "alpha.example.com" }));
    const overlay = document.createElement("div");
    overlay.setAttribute("aria-modal", "true");
    document.body.appendChild(overlay);
    try {
      fireEvent.keyDown(window, { key: "Escape" });
      expect(screen.getByRole("dialog", { name: "alpha.example.com" })).toBeInTheDocument();
    } finally {
      overlay.remove();
    }
  });

  it("選択中の項目が一覧から消えたら詳細を閉じる", () => {
    const { rerender } = renderGrid();
    fireEvent.click(screen.getByRole("button", { name: "gamma.example.com" }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    rerender(
      <CardGridView<Item>
        items={ITEMS.slice(0, 2)}
        getKey={(item) => item.id}
        getSearchText={(item) => item.name}
        getCard={(item) => ({ title: item.name })}
        renderDetail={(item) => <p>{item.name}</p>}
      />,
    );
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});
