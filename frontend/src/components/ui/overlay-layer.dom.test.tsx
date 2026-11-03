import assert from "node:assert/strict";
import React, { useState } from "react";
import { JSDOM } from "jsdom";
const dom = new JSDOM('<!doctype html><html><body></body></html>', { url: 'http://localhost' });
for (const [key, value] of Object.entries({ window: dom.window, document: dom.window.document, navigator: dom.window.navigator, HTMLElement: dom.window.HTMLElement, HTMLInputElement: dom.window.HTMLInputElement, Element: dom.window.Element, Node: dom.window.Node, NodeFilter: dom.window.NodeFilter, DocumentFragment: dom.window.DocumentFragment, MutationObserver: dom.window.MutationObserver, Event: dom.window.Event, CustomEvent: dom.window.CustomEvent, getComputedStyle: dom.window.getComputedStyle.bind(dom.window), React, IS_REACT_ACT_ENVIRONMENT: true })) Object.defineProperty(globalThis, key, { value, configurable: true, writable: true });
Object.defineProperty(globalThis, 'ResizeObserver', {value: class { observe() {} disconnect() {} unobserve() {} }, configurable:true});
async function run() {
 const { render, fireEvent, waitFor, cleanup } = await import('@testing-library/react');
 const { Dialog, DialogContent, DialogTitle } = await import('./dialog');
 const { Sheet, SheetContent, SheetTitle } = await import('./sheet');
 const { AlertDialog, AlertDialogContent, AlertDialogTitle, AlertDialogDescription } = await import('./alert-dialog');
 function Test() {
  const [first,setFirst]=useState(false), [second,setSecond]=useState(false), [third,setThird]=useState(false);
  return <><button onClick={()=>setFirst(true)}>打开一级</button>
   <Sheet open={first} onOpenChange={setFirst}><SheetContent aria-describedby={undefined}><SheetTitle>一级</SheetTitle><button onClick={()=>setSecond(true)}>打开二级</button><button onClick={()=>setFirst(false)}>关闭一级</button></SheetContent></Sheet>
   <Dialog open={second} onOpenChange={setSecond}><DialogContent aria-describedby={undefined}><DialogTitle>二级</DialogTitle><button onClick={()=>setThird(true)}>打开三级</button><button onClick={()=>setSecond(false)}>关闭二级</button></DialogContent></Dialog>
   <AlertDialog open={third} onOpenChange={setThird}><AlertDialogContent><AlertDialogTitle>三级</AlertDialogTitle><AlertDialogDescription>确认三级操作</AlertDialogDescription><button onClick={()=>setThird(false)}>关闭三级</button></AlertDialogContent></AlertDialog>
  </>;
 }
 const view=render(<Test/>);
 const surface=(title:string)=>view.getByRole(title==='三级'?'alertdialog':'dialog',{name:title});
 fireEvent.click(view.getByText('打开一级'));
 await waitFor(()=>assert.equal(surface('一级').getAttribute('data-overlay-kind'),'drawer'));
 fireEvent.click(view.getByText('打开二级'));
 await waitFor(()=>{assert.equal(surface('二级').getAttribute('data-overlay-level'),'2');assert.equal(surface('二级').getAttribute('data-overlay-kind'),'modal');});
 fireEvent.click(view.getByText('打开三级'));
 await waitFor(()=>{assert.equal(surface('三级').getAttribute('data-overlay-level'),'3');assert.equal(surface('三级').getAttribute('data-overlay-kind'),'modal');});
 fireEvent.click(view.getByText('关闭三级'));fireEvent.click(view.getByText('关闭二级'));fireEvent.click(view.getByText('关闭一级'));
 await waitFor(()=>assert.equal(document.querySelectorAll('[data-overlay-kind]').length,0));
 fireEvent.click(view.getByText('打开一级'));
 await waitFor(()=>assert.equal(surface('一级').getAttribute('data-overlay-level'),'1'));
 cleanup();await waitFor(()=>assert.notEqual(document.body.style.pointerEvents,'none'));
 console.log('overlay layer: primary drawer; sibling secondary/tertiary modal; reset/body unlock passed');
}
void run().catch(error=>{console.error(error);process.exit(1);});
