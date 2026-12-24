import type { Schemas } from "../../lib/api";

export type Block = Schemas["BlockPreview"];

export interface ListItem {
  block: Block;
  /** The lists that stand under this item. */
  lists: List[];
}

export interface List {
  ordered: boolean;
  items: ListItem[];
}

export type Piece = { kind: "block"; block: Block } | { kind: "list"; list: List };

/**
 * The document's blocks with its lists put together. The server sends each item on its own, with how deep it
 * stands; a page needs the lists nested in one another.
 */
export function pieces(blocks: Block[]): Piece[] {
  const found: Piece[] = [];
  // The lists that are open, the outermost first, and how deep each stands.
  let open: { list: List; level: number }[] = [];

  for (const block of blocks) {
    if (block.kind !== "item") {
      open = [];
      found.push({ kind: "block", block });
      continue;
    }
    while (open.length && open.at(-1)!.level > block.level) open.pop();
    let current = open.at(-1);
    // Numbers after bullets at the same depth: another list begins.
    if (current && current.level === block.level && current.list.ordered !== block.ordered) {
      open.pop();
      current = undefined;
    }
    if (!current || current.level < block.level) {
      const list: List = { ordered: block.ordered, items: [] };
      const above = open.at(-1)?.list.items.at(-1);
      if (above) above.lists.push(list);
      else found.push({ kind: "list", list });
      current = { list, level: block.level };
      open.push(current);
    }
    current.list.items.push({ block, lists: [] });
  }
  return found;
}
