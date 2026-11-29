"use client";

import type { LibraryFile } from "@/lib/api";
import { libraryMaterialIssue, ordinaryFileExtensions } from "@/lib/library-material";
import EnhancedFilePicker from "./EnhancedFilePicker";

export function LibraryMaterialPicker({ open, onClose, onSelect, extensions = ordinaryFileExtensions, closeOnSelect = true }: {
  open: boolean; onClose: () => void; onSelect: (file: LibraryFile) => void; extensions?: string[]; closeOnSelect?: boolean;
}) {
  return <EnhancedFilePicker open={open} onClose={onClose} maxFiles={1} selectAsInput
    selectionIssue={file => libraryMaterialIssue(file, extensions)} onConfirm={items => {
      if (items[0]) onSelect(items[0].file);
      if (closeOnSelect) onClose();
    }} />;
}
