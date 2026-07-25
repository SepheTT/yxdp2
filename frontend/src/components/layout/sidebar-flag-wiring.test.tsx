import assert from "node:assert/strict";
import { createRequire } from "node:module";
import React from "react";

import { isSchedulerNavigationEnabled } from "./app-sidebar";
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

const chatDisabledMarkup = renderToStaticMarkup(
  <MobilePrimaryNavView
    enabled
    chatEnabled={false}
    pathname="/library"
  />,
);
assert.doesNotMatch(chatDisabledMarkup, /href="\/chat"/);
assert.match(chatDisabledMarkup, /href="\/my-skills"/);
assert.match(chatDisabledMarkup, /href="\/library"/);
assert.match(chatDisabledMarkup, /href="\/skill-runs"/);
assert.match(chatDisabledMarkup, /grid-cols-3/);

const chatEnabledMarkup = renderToStaticMarkup(
  <MobilePrimaryNavView
    enabled
    chatEnabled
    pathname="/chat"
  />,
);
assert.match(chatEnabledMarkup, /href="\/chat"/);
assert.match(chatEnabledMarkup, /grid-cols-4/);

console.log("sidebar feature-flag wiring tests passed");
