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

  it("status を渡したカードにだけ状態バッジを出す", () => {
    renderGrid({
      getCard: (item) => ({
        title: item.name,
        status: item.id === "a" ? { label: "更新あり", tone: "info" } : undefined,
      }),
    });
    const badges = screen.getAllByText("更新あり");
    expect(badges).toHaveLength(1);
    expect(badges[0]).toHaveClass("ops-badge", "ops-badge-info", "ops-cg-status");
    const owner = screen.getByRole("button", { name: "alpha.example.com" });
    expect(within(owner).getByText("更新あり")).toBeInTheDocument();
  });

  it("sortOptions を渡すと選択欄を出し、先頭の並び順で表示して、選択で並べ替える", () => {
    const titlesInOrder = () =>
      screen.getAllByRole("listitem").map((li) => within(li).getByRole("button").getAttribute("aria-label"));
    renderGrid({
      sortOptions: [
        { id: "name-desc", label: "名前の降順", compare: (a, b) => b.name.localeCompare(a.name) },
        { id: "name-asc", label: "名前の昇順", compare: (a, b) => a.name.localeCompare(b.name) },
      ],
    });
    expect(titlesInOrder()).toEqual(["gamma.example.com", "beta.example.com", "alpha.example.com"]);

    fireEvent.change(screen.getByLabelText("並び順"), { target: { value: "name-asc" } });
    expect(titlesInOrder()).toEqual(["alpha.example.com", "beta.example.com", "gamma.example.com"]);
    // 渡された items 自体は並べ替えない
    expect(ITEMS.map((item) => item.id)).toEqual(["a", "b", "c"]);
  });

  it("sortOptions がなければ並び順の選択欄を出さず、渡された順のまま表示する", () => {
    renderGrid();
    expect(screen.queryByLabelText("並び順")).not.toBeInTheDocument();
    const names = screen.getAllByRole("listitem").map((li) => within(li).getByRole("button").getAttribute("aria-label"));
    expect(names).toEqual(["alpha.example.com", "beta.example.com", "gamma.example.com"]);
  });

  it("pageSize を超えるときだけページ送りを出し、前へ・次へで表示を切り替える", () => {
    renderGrid({ pageSize: 2 });
    const pager = screen.getByRole("navigation", { name: "ページ送り" });
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
    expect(within(pager).getByText("1 / 2 ページ")).toBeInTheDocument();
    expect(within(pager).getByRole("button", { name: "前へ" })).toBeDisabled();
    // 件数表示は絞り込み後の全件数のまま
    expect(screen.getByText("3 / 3 件")).toBeInTheDocument();

    fireEvent.click(within(pager).getByRole("button", { name: "次へ" }));
    expect(screen.getAllByRole("listitem")).toHaveLength(1);
    expect(screen.getByRole("button", { name: "gamma.example.com" })).toBeInTheDocument();
    expect(within(pager).getByText("2 / 2 ページ")).toBeInTheDocument();
    expect(within(pager).getByRole("button", { name: "次へ" })).toBeDisabled();

    fireEvent.click(within(pager).getByRole("button", { name: "前へ" }));
    expect(screen.getByRole("button", { name: "alpha.example.com" })).toBeInTheDocument();
  });

  it("全件が pageSize 以下、または pageSize 未指定ならページ送りを出さない", () => {
    const { unmount } = renderGrid({ pageSize: 3 });
    expect(screen.queryByRole("navigation", { name: "ページ送り" })).not.toBeInTheDocument();
    unmount();
    renderGrid();
    expect(screen.queryByRole("navigation", { name: "ページ送り" })).not.toBeInTheDocument();
  });

  it("検索や並び順を変えると1ページ目へ戻り、絞り込みで存在しないページを指さない", () => {
    renderGrid({
      pageSize: 2,
      sortOptions: [
        { id: "asc", label: "昇順", compare: (a, b) => a.name.localeCompare(b.name) },
        { id: "desc", label: "降順", compare: (a, b) => b.name.localeCompare(a.name) },
      ],
    });
    const pager = screen.getByRole("navigation", { name: "ページ送り" });
    fireEvent.click(within(pager).getByRole("button", { name: "次へ" }));
    expect(within(pager).getByText("2 / 2 ページ")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("並び順"), { target: { value: "desc" } });
    expect(screen.getByText("1 / 2 ページ")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "次へ" }));
    fireEvent.change(screen.getByLabelText("検索"), { target: { value: "alpha" } });
    expect(screen.queryByRole("navigation", { name: "ページ送り" })).not.toBeInTheDocument();
    expect(screen.getAllByRole("listitem")).toHaveLength(1);
    expect(screen.getByRole("button", { name: "alpha.example.com" })).toBeInTheDocument();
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
