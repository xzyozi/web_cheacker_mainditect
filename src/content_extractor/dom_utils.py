from typing import List

from .dom_treeSt import DOMTreeSt
from .scorer import MainContentScorer


def flatten_dom_tree(node: DOMTreeSt) -> List[DOMTreeSt]:
    """
    指定されたDOMTreeStノードをルートとして、すべての子孫ノードを含む平坦なリストを返します。
    """
    nodes = [node]
    for child in node.children:
        nodes.extend(flatten_dom_tree(child))
    return nodes


def rescore_main_content_with_children(main_content: DOMTreeSt) -> List[DOMTreeSt]:
    """
    メインコンテンツ候補とその子ノードを再評価し、スコアの高い順にソートしたリストを返します。

    Args:
        main_content (DOMTreeSt): 評価対象のメインコンテンツ候補ノード。

    Returns:
        List[DOMTreeSt]: 再評価され、スコアでソートされたノードのリスト。

    Raises:
        TypeError: main_contentがDOMTreeStでない場合に発生します。
    """
    if not isinstance(main_content, DOMTreeSt):
        raise TypeError("main_content must be a DOMTreeSt")

    main_rect = main_content.rect
    main_width = main_rect.width
    main_height = main_rect.height

    # ツリーをフラットなリストに変換
    scorer_list = flatten_dom_tree(main_content)

    scorer = MainContentScorer(scorer_list, main_width, main_height, origin_x=main_rect.x, origin_y=main_rect.y)

    scored_nodes = scorer.score_parent_and_children()

    scored_nodes.sort(key=lambda x: x.score, reverse=True)

    return scored_nodes
