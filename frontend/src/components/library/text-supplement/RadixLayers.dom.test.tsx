import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";
const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({
  window: dom.window,
  self: dom.window,
  document: dom.window.document,
  navigator: dom.window.navigator,
  HTMLElement: dom.window.HTMLElement,
  HTMLInputElement: dom.window.HTMLInputElement,
  HTMLTextAreaElement: dom.window.HTMLTextAreaElement,
  Element: dom.window.Element,
  Node: dom.window.Node,
  NodeFilter: dom.window.NodeFilter,
  DocumentFragment: dom.window.DocumentFragment,
  MutationObserver: dom.window.MutationObserver,
  Event: dom.window.Event,
  CustomEvent: dom.window.CustomEvent,
  FocusEvent: dom.window.FocusEvent,
  PointerEvent: dom.window.MouseEvent,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
  React,
}))
  Object.defineProperty(globalThis, key, { value, configurable: true });
Object.assign(globalThis, {
  IS_REACT_ACT_ENVIRONMENT: true,
  ResizeObserver: class {
    observe() {}
    unobserve() {}
    disconnect() {}
  },
});
Object.defineProperty(globalThis, "localStorage", {
  value: { getItem: () => null, setItem() {}, removeItem() {} },
  configurable: true,
});
Object.defineProperty(dom.window, "matchMedia", {
  value: () => ({
    matches: false,
    addListener() {},
    removeListener() {},
    addEventListener() {},
    removeEventListener() {},
  }),
});
for (const method of [
  "scrollIntoView",
  "hasPointerCapture",
  "setPointerCapture",
  "releasePointerCapture",
])
  Object.defineProperty(dom.window.HTMLElement.prototype, method, {
    value() {
      return false;
    },
    configurable: true,
  });
Object.defineProperty(globalThis.URL, "createObjectURL", {
  value: () => "blob:test-page",
  configurable: true,
});
Object.defineProperty(globalThis.URL, "revokeObjectURL", { value() {}, configurable: true });
Object.defineProperty(dom.window, "PointerEvent", { value: dom.window.MouseEvent, configurable: true });
const { render, screen, fireEvent, waitFor, cleanup } = require('@testing-library/react');
const { Sheet, SheetContent, SheetTitle } = require('@/components/ui/sheet');
const { Dialog, DialogContent, DialogTitle } = require('@/components/ui/dialog');
const { DropdownMenu, DropdownMenuTrigger, DropdownMenuContent, DropdownMenuItem } = require('@/components/ui/dropdown-menu');
const { Popover, PopoverTrigger, PopoverContent } = require('@/components/ui/popover');
let selected = 0;
function Harness() {
  const [sheet,setSheet] = React.useState(true), [dialog,setDialog] = React.useState(false);
  return <>
    <Sheet open={sheet} onOpenChange={setSheet}><SheetContent><SheetTitle>正文抽屉</SheetTitle>
      <DropdownMenu><DropdownMenuTrigger>段落菜单</DropdownMenuTrigger><DropdownMenuContent>
        <DropdownMenuItem onSelect={() => selected++}>改这段</DropdownMenuItem>
      </DropdownMenuContent></DropdownMenu>
      <Popover><PopoverTrigger>含更正</PopoverTrigger><PopoverContent><a href='#original'>在原 PDF 中查看</a></PopoverContent></Popover>
      <button onClick={() => setSheet(false)}>关抽屉</button>
    </SheetContent></Sheet>
    <DropdownMenu><DropdownMenuTrigger>管理</DropdownMenuTrigger><DropdownMenuContent>
      <DropdownMenuItem onSelect={() => setDialog(true)}>正文补录待确认</DropdownMenuItem>
    </DropdownMenuContent></DropdownMenu>
    <Dialog open={dialog} onOpenChange={setDialog}><DialogContent><DialogTitle>待确认清单</DialogTitle><button onClick={() => setDialog(false)}>关清单</button></DialogContent></Dialog>
  </>;
}
async function menu(label: string) {
  fireEvent.pointerDown(screen.getByRole('button',{name:label}),{button:0,ctrlKey:false,pointerType:'mouse'});
  await screen.findByRole('menu');
}
async function main() {
  render(<Harness />);
  await menu('段落菜单');
  const item = await screen.findByRole('menuitem',{name:'改这段'});
  assert.equal(getComputedStyle(item).pointerEvents,'auto','menu must receive real pointer input inside modal Sheet');
  fireEvent.click(item); await waitFor(() => assert.equal(selected,1));
  await menu('段落菜单'); fireEvent.keyDown(screen.getByRole('menu'),{key:'Escape',code:'Escape'});
  await waitFor(() => assert.equal(screen.queryByRole('menu'),null));
  assert.ok(screen.getByText('正文抽屉'),'Escape closes only menu');
  fireEvent.click(screen.getByRole('button',{name:'含更正'}));
  const link=await screen.findByRole('link',{name:'在原 PDF 中查看'});
  assert.equal(getComputedStyle(link).pointerEvents,'auto');
  fireEvent.keyDown(link,{key:'Escape',code:'Escape'});
  await waitFor(() => assert.equal(screen.queryByRole('link'),null));
  assert.ok(screen.getByText('正文抽屉'),'Escape closes only popover');
  fireEvent.click(screen.getByRole('button',{name:'关抽屉'}));
  await waitFor(() => assert.equal(document.body.style.pointerEvents,''));
  await menu('管理'); fireEvent.click(screen.getByRole('menuitem',{name:'正文补录待确认'}));
  await screen.findByText('待确认清单'); fireEvent.click(screen.getByRole('button',{name:'关清单'}));
  await waitFor(() => assert.equal(document.body.style.pointerEvents,''),{timeout:2000});
  assert.equal(screen.queryByRole('dialog'),null); cleanup();
  console.log('Radix layers: pointer menu, pointer popover, menu Escape, popover Escape, menu-to-dialog cleanup: 5 passed');
}
void main().catch(e => {console.error(e);process.exitCode=1;});
