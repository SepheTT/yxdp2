import assert from 'node:assert/strict';
import { test } from 'node:test';
import React from 'react';
import { JSDOM } from 'jsdom';
const dom = new JSDOM('<!doctype html><html><body></body></html>', { url: 'http://localhost/missing' });
for (const [key,value] of Object.entries({window:dom.window, self:dom.window, document:dom.window.document, navigator:dom.window.navigator, HTMLElement:dom.window.HTMLElement, Node:dom.window.Node}))
  Object.defineProperty(globalThis,key,{value,configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
function mock(path:string,exports:object){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as never;}
let profile='standard', backs=0;
const replacements:string[]=[];
mock('@/lib/auth-context',{useAuth:()=>({user:{access_profile:profile}})});
mock('next/navigation',{useRouter:()=>({back:()=>backs++,replace:(href:string)=>replacements.push(href)})});
const {render,cleanup,fireEvent}=require('@testing-library/react') as typeof import('@testing-library/react');
const NotFound=require('./not-found').default;
test('404 is Chinese, has home and back actions, and direct navigation has a usable fallback',()=>{
  const view=render(<NotFound/>);
  assert.ok(view.getByRole('heading',{name:'页面不存在或已被移除'}));
  assert.equal(view.getByRole('link',{name:'返回首页'}).getAttribute('href'),'/');
  fireEvent.click(view.getByRole('button',{name:'返回上一页'}));assert.equal(replacements.at(-1),'/');
  dom.window.history.pushState({},'', '/second');
  fireEvent.click(view.getByRole('button',{name:'返回上一页'}));assert.equal(backs,1);cleanup();
});
test('chat-first home follows existing available chat entry; page does not label missing as forbidden',()=>{
  profile='chat_first';const view=render(<NotFound/>);
  assert.equal(view.getByRole('link',{name:'返回首页'}).getAttribute('href'),'/chat');
  assert.equal(view.queryByText('无权访问'),null);cleanup();
});
