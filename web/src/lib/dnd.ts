// Thin Svelte actions over pragmatic-drag-and-drop. Each drop target carries plain data; the board's
// single monitor decides what a drop means, so every drop becomes exactly one store action.

import { combine } from '@atlaskit/pragmatic-drag-and-drop/combine';
import { draggable, dropTargetForElements } from '@atlaskit/pragmatic-drag-and-drop/element/adapter';
import { attachClosestEdge, extractClosestEdge, type Edge } from '@atlaskit/pragmatic-drag-and-drop-hitbox/closest-edge';
import type { Horizon } from './periods';

/** A goal row as a drop target: where it is, and (in a tree) the parent it shows under, if any. */
export type GoalTarget = { kind: 'goal'; id: string; horizon: Horizon | null; period_start: string | null; parentId: string | null };
export type DropData =
  | GoalTarget
  | { kind: 'slot'; horizon: Horizon; period_start: string | null }
  | { kind: 'page'; horizon: Horizon; delta: -1 | 1 }
  | { kind: 'rail' };
/** Dropping onto a row: reorder above/below it, or nest when the dragged row would sit more than NEST_PX
 *  right of the target's indentation (the "ghost" position, so it works the same across columns). */
export type Instruction = 'child' | 'blocked' | null;
export const NEST_PX = 24;
const INDENT = 16; // px per tree level

export const isGoalDrag = (data: Record<string | symbol, unknown>) => typeof data.goalId === 'string';
export const edgeOf = (data: Record<string | symbol, unknown>): Edge | null => extractClosestEdge(data);
export const instructionOf = (data: Record<string | symbol, unknown>): Instruction => (data.instruction as Instruction) ?? null;

/** A goal row: draggable, and a drop target that reports the nearer edge, or a make-child instruction. */
export function goalRow(
  el: HTMLElement,
  params: {
    id: string;
    target: DropData | null;
    /** Tree level it shows at; above 0 it's under a parent (dragging it to a column's top level takes it out). */
    depth?: number;
    canNest?: (sourceId: string) => boolean;
    onDragging?: (d: boolean) => void;
    onEdge?: (e: Edge | Instruction | null) => void;
  },
) {
  let p = params;
  const instruction = (source: Record<string | symbol, unknown>, clientX: number, element: Element): Instruction => {
    if (source.goalId === p.id || !p.canNest || typeof source.grabX !== 'number') return null;
    const ghost = clientX - source.grabX + INDENT * Number(source.depth ?? 0); // where the dragged row's content would start
    const target = element.getBoundingClientRect().left + INDENT * (p.depth ?? 0);
    if (ghost - target <= NEST_PX) return null;
    return p.canNest(source.goalId as string) ? 'child' : 'blocked';
  };
  const cleanup = combine(
    draggable({
      element: el,
      // grabX/grabY: where inside the element the pointer took hold, so a dropped time block keeps its
      // offset and a row knows where its ghost is (nesting).
      getInitialData: ({ input, element }) => {
        const r = element.getBoundingClientRect();
        return { goalId: p.id, grabX: input.clientX - r.left, grabY: input.clientY - r.top, depth: p.depth ?? 0, nested: (p.depth ?? 0) > 0 };
      },
      onDragStart: () => p.onDragging?.(true),
      onDrop: () => p.onDragging?.(false),
    }),
    dropTargetForElements({
      element: el,
      canDrop: ({ source }) => isGoalDrag(source.data) && !!p.target,
      getData: ({ input, element, source }) => ({
        ...attachClosestEdge({ ...(p.target ?? {}) }, { input, element, allowedEdges: ['top', 'bottom'] }),
        instruction: instruction(source.data, input.clientX, element),
      }),
      onDrag: ({ self, source }) => p.onEdge?.(source.data.goalId === p.id ? null : instructionOf(self.data) ?? extractClosestEdge(self.data)),
      onDragLeave: () => p.onEdge?.(null),
      onDrop: () => p.onEdge?.(null),
    }),
  );
  return { update: (next: typeof params) => (p = next), destroy: cleanup };
}

/** Any other drop zone (a column body, a page arrow, the hour grid, a rail). */
export function dropZone(
  el: HTMLElement,
  params: { data: DropData; onEnter?: () => void; onLeave?: () => void; onOver?: (active: boolean) => void },
) {
  let p = params;
  const cleanup = dropTargetForElements({
    element: el,
    canDrop: ({ source }) => isGoalDrag(source.data),
    getData: () => ({ ...p.data }),
    onDragEnter: () => { p.onEnter?.(); p.onOver?.(true); },
    onDragLeave: () => { p.onLeave?.(); p.onOver?.(false); },
    onDrop: () => { p.onLeave?.(); p.onOver?.(false); },
  });
  return { update: (next: typeof params) => (p = next), destroy: cleanup };
}
