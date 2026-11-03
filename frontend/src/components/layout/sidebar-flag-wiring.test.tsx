import assert from "node:assert/strict";
import { createRequire } from "node:module";
import React from "react";

import {
  isEmbeddedTaskListVisible,
  isSchedulerNavigationEnabled,
} from "./app-sidebar";
import { MobilePrimaryNavView } from "./mobile-primary-nav";

const { renderToStaticMarkup } = createRequire(import.meta.url)("react-dom/server") as {
  renderToStaticMarkup: (element: React.ReactElement) => string;
};

assert.equal(
  isSchedulerNavigationEnabled({
    statusUnknown: true,
    flags: { scheduler: true },
  }),
  false,
);
assert.equal(
  isSchedulerNavigationEnabled({
    statusUnknown: false,
    flags: { scheduler: true },
  }),
  true,
);

assert.equal(
  isEmbeddedTaskListVisible({
    productShellEnabled: true,
    chatEnabled: true,
    isMobile: false,
    sidebarState: "expanded",
  }),
  true,
);
assert.equal(
  isEmbeddedTaskListVisible({
    productShellEnabled: true,
    chatEnabled: true,
    isMobile: false,
    sidebarState: "collapsed",
  }),
  false,
);
assert.equal(
  isEmbeddedTaskListVisible({
    productShellEnabled: true,
    chatEnabled: true,
    isMobile: true,
    sidebarState: "collapsed",
  }),
  true,
);
assert.equal(
  isEmbeddedTaskListVisible({
    productShellEnabled: true,
    chatEnabled: false,
    isMobile: false,
    sidebarState: "expanded",
  }),
  false,
);

const chatDisabledMarkup = renderToStaticMarkup(
  <MobilePrimaryNavView
    enabled
    chatEnabled={false}
    pathname="/library"
  />,
);
assert.doesNotMatch(chatDisabledMarkup, /href="\/chat"/);
assert.match(chatDisabledMarkup, /href="\/my-skills"/);
assert.match(chatDisabledMarkup, /href="\/patient-records"/);
assert.match(chatDisabledMarkup, /href="\/"/);
assert.match(chatDisabledMarkup, /href="\/skill-runs"/);
assert.match(chatDisabledMarkup, /grid-cols-4/);

const chatEnabledMarkup = renderToStaticMarkup(
  <MobilePrimaryNavView
    enabled
    chatEnabled
    pathname="/chat"
  />,
);
assert.match(chatEnabledMarkup, /href="\/chat"/);
assert.match(chatEnabledMarkup, /grid-cols-5/);

console.log("sidebar feature-flag wiring tests passed");
