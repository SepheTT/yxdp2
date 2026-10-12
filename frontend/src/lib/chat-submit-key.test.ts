import assert from "node:assert/strict";
import { isChatSubmitKey } from "./chat-submit-key";
assert.equal(isChatSubmitKey({ key: "Enter", shiftKey: false, nativeEvent: {} }), true);
assert.equal(isChatSubmitKey({ key: "Enter", shiftKey: true, nativeEvent: {} }), false);
assert.equal(isChatSubmitKey({ key: "Enter", shiftKey: false, nativeEvent: { isComposing: true } }), false);
assert.equal(isChatSubmitKey({ key: "Enter", shiftKey: false, nativeEvent: { keyCode: 229 } }), false);
assert.equal(isChatSubmitKey({ key: "a", shiftKey: false, nativeEvent: {} }), false);
console.log("chat submit key: 5 cases passed");
