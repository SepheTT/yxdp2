import assert from 'node:assert/strict';
import {test} from 'node:test';
import React,{useCallback,useRef} from 'react';
import {JSDOM} from 'jsdom';
const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost/chat/s#message-hit%3A1'});
for(const [key,value] of Object.entries({window:dom.window,document:dom.window.document,navigator:dom.window.navigator,HTMLElement:dom.window.HTMLElement,Node:dom.window.Node}))
 Object.defineProperty(globalThis,key,{value,configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
let scrolled=0,stopped=0;
dom.window.HTMLElement.prototype.scrollIntoView=function(){scrolled++;};
const {useChatSearchLocator}=require('./useChatSearchLocator');
const {render,cleanup,act}=require('@testing-library/react') as typeof import('@testing-library/react');
function Harness({visible,revision=0}:{visible:boolean;revision?:number}){
 const ref=useRef<HTMLDivElement>(null);const stop=useCallback(()=>{stopped++;},[]);
 useChatSearchLocator(ref,revision,stop);
 return <div ref={ref}>{visible?<div id="message-hit:1">合成消息</div>:null}</div>;
}
test('locator waits for loaded message, scrolls once across updates and supports same-chat hash navigation',()=>{
 const view=render(<Harness visible={false}/>);assert.equal(scrolled,0);
 view.rerender(<Harness visible revision={1}/>);assert.equal(scrolled,1);assert.equal(stopped,1);
 view.rerender(<Harness visible revision={2}/>);assert.equal(scrolled,1);
 act(()=>window.dispatchEvent(new dom.window.HashChangeEvent('hashchange')));assert.equal(scrolled,2);cleanup();
});
test('missing or malformed locator keeps conversation open without throwing',()=>{
 dom.window.history.replaceState({},'','#message-%broken');
 const view=render(<Harness visible/>);assert.ok(view.getByText('合成消息'));cleanup();
 dom.window.history.replaceState({},'','#message-outside');
 const fallback=render(<Harness visible/>);assert.ok(fallback.getByText('合成消息'));cleanup();
});
