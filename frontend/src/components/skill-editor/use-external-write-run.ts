"use client";

/**
 * The external-write half of a saved-version Preview, as one owner.
 *
 * The editor page used to hold this as five loose pieces of state, and the run
 * entry consulted a different combination of them than the panel rendered. That
 * is how a run could start while the operation catalog was still loading: zero
 * write targets read as "this version writes nothing", and the veto agreed.
 *
 * Here the catalog's *state* is tracked explicitly and one gate
 * (`externalWriteRunGate`) answers "may this run start, and with what" for both
 * the veto and the screen, so they cannot disagree.
 */

import { useCallback, useEffect, useMemo, useState } from "react";

import { getExternalOperationCatalog, type ExternalOperationCatalog } from "@/lib/api";
import type { ExternalWriteTarget } from "./workflow-mode/v2/WorkflowV2ExternalWriteDialog";

import type { OperationBinding } from "./external-operation-selection";
import {
  externalWriteRunGate,
  externalWriteTargets,
  type ExternalCatalogStatus,
  type ExternalWriteGate,
  type ExternalWriteTestMode,
} from "./external-write-test-state";

export type ExternalWriteRunControl = {
  gate: ExternalWriteGate;
  /** The bound writes, named; empty until the catalog is ready. */
  targets: ExternalWriteTarget[];
  /** The choice for the *next* run. What a past run did is a host fact. */
  mode: ExternalWriteTestMode | null;
  confirmOpen: boolean;
  openConfirm: () => void;
  cancelConfirm: () => void;
  /** Record the choice and resume the run the veto stopped. */
  confirm: (mode: ExternalWriteTestMode) => void;
  /** Bumped by `confirm`; handed to the run entry as its resume token. */
  runToken: number;
  /** Veto for the run entry: false means nothing leaves the browser. */
  beforeRun: () => boolean;
  /** Exactly what this run should send. `{}` when the gate is not open. */
  runtimeOptions: Record<string, unknown>;
};

export function useExternalWriteRunControl(input: {
  savedVersionRun: boolean;
  /** The *saved* version's bindings; an unsaved tick adds no target. */
  bindings: OperationBinding[];
  /** Identity of the version being tested. A change resets the choice. */
  versionKey: string;
  /** Injected in tests; production always reads the member-safe catalog. */
  loadCatalog?: () => Promise<ExternalOperationCatalog>;
}): ExternalWriteRunControl {
  const { savedVersionRun, bindings, versionKey, loadCatalog } = input;
  const [catalog, setCatalog] = useState<ExternalOperationCatalog | null>(null);
  const [catalogStatus, setCatalogStatus] = useState<ExternalCatalogStatus>("loading");
  const [mode, setMode] = useState<ExternalWriteTestMode | null>(null);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [runToken, setRunToken] = useState(0);

  const bindingCount = bindings.length;

  // A version switch must not carry another row's choice.
  useEffect(() => {
    setMode(null);
    setConfirmOpen(false);
  }, [versionKey]);

  useEffect(() => {
    if (bindingCount === 0) {
      // Nothing to resolve, so nothing is pending: an unbound version is never
      // held up waiting for a catalog it does not need.
      setCatalogStatus("ready");
      return;
    }
    let alive = true;
    setCatalogStatus("loading");
    const load = loadCatalog ?? (() => getExternalOperationCatalog());
    void load()
      .then((next) => { if (alive) { setCatalog(next); setCatalogStatus("ready"); } })
      .catch(() => { if (alive) { setCatalog(null); setCatalogStatus("failed"); } });
    return () => { alive = false; };
  }, [bindingCount, loadCatalog, versionKey]);

  const gate = useMemo(
    () => externalWriteRunGate({ savedVersionRun, bindings, catalogStatus, catalog, chosenMode: mode }),
    [bindings, catalog, catalogStatus, mode, savedVersionRun],
  );
  const targets = useMemo(() => externalWriteTargets(bindings, catalog), [bindings, catalog]);

  const beforeRun = useCallback(() => {
    if (gate.kind === "confirm") {
      setConfirmOpen(true);
      return false;
    }
    return gate.kind === "allowed";
  }, [gate]);

  const confirm = useCallback((next: ExternalWriteTestMode) => {
    setMode(next);
    setConfirmOpen(false);
    setRunToken((token) => token + 1);
  }, []);

  return {
    gate,
    targets,
    mode,
    confirmOpen,
    openConfirm: useCallback(() => setConfirmOpen(true), []),
    cancelConfirm: useCallback(() => setConfirmOpen(false), []),
    confirm,
    runToken,
    beforeRun,
    runtimeOptions: gate.kind === "allowed" ? gate.runtimeOptions : {},
  };
}
