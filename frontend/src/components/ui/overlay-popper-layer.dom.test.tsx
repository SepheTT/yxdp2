/** 弹窗里的下拉（Select / DropdownMenu / Popover）层级必须高于所属弹窗的遮罩与内容，页面上的保持 z-50。 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";
const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://localhost" });
for (const [key, value] of Object.entries({ window: dom.window, document: dom.window.document, navigator: dom.window.navigator, HTMLElement: dom.window.HTMLElement, HTMLInputElement: dom.window.HTMLInputElement, Element: dom.window.Element, Node: dom.window.Node, NodeFilter: dom.window.NodeFilter, DocumentFragment: dom.window.DocumentFragment, MutationObserver: dom.window.MutationObserver, Event: dom.window.Event, CustomEvent: dom.window.CustomEvent, getComputedStyle: dom.window.getComputedStyle.bind(dom.window), React, IS_REACT_ACT_ENVIRONMENT: true })) Object.defineProperty(globalThis, key, { value, configurable: true, writable: true });
Object.defineProperty(globalThis, "ResizeObserver", { value: class { observe() {} disconnect() {} unobserve() {} }, configurable: true });
Object.assign(dom.window.HTMLElement.prototype, { hasPointerCapture: () => false, releasePointerCapture() {}, scrollIntoView() {} });

const z = (element: Element | null) => Number((element as HTMLElement | null)?.style.zIndex || 0);

async function run() {
  const { render, waitFor, cleanup } = await import("@testing-library/react");
  const { Dialog, DialogContent, DialogTitle } = await import("./dialog");
  const { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } = await import("./select");
  const { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } = await import("./dropdown-menu");
  const { Popover, PopoverContent, PopoverTrigger } = await import("./popover");

  const view = render(<Dialog open onOpenChange={() => {}}><DialogContent aria-describedby={undefined}>
    <DialogTitle>新建定时任务</DialogTitle>
    <Select open value="a" onValueChange={() => {}}><SelectTrigger><SelectValue /></SelectTrigger>
      <SelectContent><SelectItem value="a">能力甲</SelectItem><SelectItem value="b">能力乙</SelectItem></SelectContent></Select>
    <DropdownMenu open modal={false}><DropdownMenuTrigger>更多</DropdownMenuTrigger><DropdownMenuContent><DropdownMenuItem>菜单项</DropdownMenuItem></DropdownMenuContent></DropdownMenu>
    <Popover open><PopoverTrigger>说明</PopoverTrigger><PopoverContent>气泡内容</PopoverContent></Popover>
  </DialogContent></Dialog>);
  const overlay = await waitFor(() => { const node = document.querySelector('[data-slot="dialog-overlay"]'); assert.ok(node); return node; });
  const content = document.querySelector('[data-slot="dialog-content"]');
  const ceiling = Math.max(z(overlay), z(content));
  assert.ok(ceiling >= 120, `dialog layer ${ceiling}`);
  for (const selector of ['[data-slot="select-content"]', "[data-radix-menu-content]", '[data-slot="popover-content"]']) {
    const node = await waitFor(() => { const found = document.querySelector(selector); assert.ok(found, selector); return found; });
    assert.ok(z(node) > ceiling, `${selector} z=${z(node)} must exceed dialog ${ceiling}`);
  }
  assert.ok(view.getAllByText("能力乙").length > 0);
  cleanup();

  const page = render(<Select open value="a" onValueChange={() => {}}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent><SelectItem value="a">页面选项</SelectItem></SelectContent></Select>);
  const pageSelect = await waitFor(() => { const found = document.querySelector('[data-slot="select-content"]'); assert.ok(found); return found; });
  assert.equal((pageSelect as HTMLElement).style.zIndex, "", "page-level select keeps class z-50");
  page.unmount();
  console.log("overlay popper layer: select/menu/popover above dialog; page select unchanged passed");
}
void run().catch(error => { console.error(error); process.exit(1); });
