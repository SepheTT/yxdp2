/**
 * Pure function tests for artifact file type labels.
 * Run with: npx tsx src/lib/artifact-file-types.test.ts
 */
import { getArtifactDisplayTypeLabel } from "./artifact-file-types";

let passed = 0;
let failed = 0;

function test(name: string, fn: () => void) {
  try {
    fn();
    passed++;
    console.log(`  ✓ ${name}`);
  } catch (e) {
    failed++;
    console.log(`  ✗ ${name}`);
    console.log(`    ${e}`);
  }
}

function assert(condition: boolean, msg = "assertion failed") {
  if (!condition) throw new Error(msg);
}

console.log("artifact-file-types tests:");

test("prefers downloadable file extension over preview content type", () => {
  assert(getArtifactDisplayTypeLabel({
    downloadFilename: "output/generated-report.pptx",
    contentType: "code",
    previewable: false,
  }) === "PPTX");
});

test("uses title extension when download filename is unavailable", () => {
  assert(getArtifactDisplayTypeLabel({
    title: "appeal.docx",
    contentType: "text",
    previewable: false,
  }) === "DOCX");
});

test("handles paths with query strings and fragments", () => {
  assert(getArtifactDisplayTypeLabel({
    downloadFilename: "output/result.pdf?download=1#page=1",
    contentType: "html",
    previewable: true,
  }) === "PDF");
});

test("falls back to preview renderer type when no extension exists", () => {
  assert(getArtifactDisplayTypeLabel({
    title: "Generated markdown",
    contentType: "markdown",
    previewable: true,
  }) === "Markdown");
});

test("does not treat numeric title suffixes as file extensions", () => {
  assert(getArtifactDisplayTypeLabel({
    title: "Result v1.2",
    contentType: "html",
    previewable: true,
  }) === "HTML");
});

test("does not use unknown title suffixes as file extensions", () => {
  assert(getArtifactDisplayTypeLabel({
    title: "Result v2.final",
    contentType: "markdown",
    previewable: true,
  }) === "Markdown");
});

test("keeps file label for non-previewable artifacts without extension", () => {
  assert(getArtifactDisplayTypeLabel({
    title: "Generated file",
    contentType: "code",
    previewable: false,
  }) === "File");
});

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
