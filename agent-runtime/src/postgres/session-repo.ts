import {
  type Entry,
  type ForkOptions,
  type Register,
  type RegisterNamespace,
  type Session,
  type SessionCreateOptions,
  type SessionRepo,
  StorageBackedSession,
  uuidv7,
} from "@earendil-works/pi-agent-core";
import type { PoolClient } from "pg";

import { applyPostgresSessionMigrations, validateSchemaName } from "./migrations.js";
import {
  acquireWriterLease,
  applyProjectionMutations,
  loadProjectionSnapshot,
  PostgresStorage,
  postgresTableNames,
  rebuildCanonicalProjections,
  type PostgresTableNames,
} from "./storage.js";
import {
  POSTGRES_STORAGE_VERSION,
  type PostgresSessionMetadata,
  type PostgresSessionRepositoryOptions,
  type PostgresStorageHandle,
  PostgresStorageError,
  PostgresStorageVersionError,
  PostgresWriterLeaseActiveError,
  resolveWriterLeaseOptions,
  type ResolvedPostgresWriterLeaseOptions,
} from "./types.js";

function zeroUsage() {
  return {
    input: 0,
    output: 0,
    cacheRead: 0,
    cacheWrite: 0,
    totalTokens: 0,
    cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
  };
}

function registerKey(namespace: RegisterNamespace, key: string): string {
  return `${namespace}\u0000${key}`;
}

function entryPayload(entry: Entry): object {
  const { id: _id, parentId: _parentId, seq: _seq, timestamp: _timestamp, type: _type, customType, ...payload } = entry;
  void customType;
  return payload;
}

async function rollbackQuietly(client: PoolClient): Promise<void> {
  try {
    await client.query("ROLLBACK");
  } catch {
    // Preserve the original failure.
  }
}

interface SessionRow {
  session_id: string;
  created_at_ms: string | number;
  storage_version: number;
  parent_session_id: string | null;
}

export interface IdempotentSessionDeleteResult {
  session_id: string;
  deleted: true;
  already_absent: boolean;
  request_id: string;
}

function safeInteger(value: string | number, label: string): number {
  const number = typeof value === "string" ? Number(value) : value;
  if (!Number.isSafeInteger(number) || number < 0) throw new PostgresStorageError(`${label} is invalid`);
  return number;
}

function metadataFromRow(row: SessionRow): PostgresSessionMetadata {
  if (row.storage_version !== POSTGRES_STORAGE_VERSION) {
    throw new PostgresStorageVersionError(
      `Session ${row.session_id} storage version ${row.storage_version} is not supported; expected ${POSTGRES_STORAGE_VERSION}`,
    );
  }
  return {
    id: row.session_id,
    createdAt: safeInteger(row.created_at_ms, "session.created_at_ms"),
    storageVersion: POSTGRES_STORAGE_VERSION,
    ...(row.parent_session_id === null ? {} : { parentSessionId: row.parent_session_id }),
  };
}

export class PostgresSessionRepository implements SessionRepo<PostgresSessionMetadata> {
  private readonly options: PostgresSessionRepositoryOptions;
  private readonly tables: PostgresTableNames;
  private readonly leaseOptions: ResolvedPostgresWriterLeaseOptions;
  private readonly activeStorages = new Set<PostgresStorage>();
  private closed = false;
  private closePromise: Promise<void> | undefined;

  constructor(options: PostgresSessionRepositoryOptions) {
    const schema = validateSchemaName(options.schema ?? "public");
    this.options = { ...options, schema };
    this.tables = postgresTableNames(schema);
    this.leaseOptions = resolveWriterLeaseOptions(options.writerLease);
  }

  async migrate(): Promise<void> {
    this.assertOpen();
    await applyPostgresSessionMigrations(this.options.pool, {
      ...(this.options.schema === undefined ? {} : { schema: this.options.schema }),
    });
  }

  async create(options: SessionCreateOptions): Promise<Session<PostgresSessionMetadata>> {
    const handle = await this.createStorage(options);
    return new StorageBackedSession(handle.metadata, handle.storage);
  }

  async createStorage(options: SessionCreateOptions): Promise<PostgresStorageHandle> {
    this.assertOpen();
    const createdAt = this.options.now?.() ?? Date.now();
    const id = options.id ?? uuidv7(createdAt);
    const ownerId = uuidv7(createdAt);
    const client = await this.options.pool.connect();
    try {
      await client.query("BEGIN");
      await this.insertInitialSession(client, id, createdAt, options.parentSessionId);
      const lease = await acquireWriterLease(client, this.tables, id, ownerId, this.leaseOptions.ttlMs);
      if (lease === undefined) throw new PostgresWriterLeaseActiveError(id);
      await client.query("COMMIT");
      const metadata: PostgresSessionMetadata = {
        id,
        createdAt,
        storageVersion: POSTGRES_STORAGE_VERSION,
        ...(options.parentSessionId === undefined ? {} : { parentSessionId: options.parentSessionId }),
      };
      return { metadata, storage: this.trackStorage(id, lease) };
    } catch (error) {
      await rollbackQuietly(client);
      throw error;
    } finally {
      client.release();
    }
  }

  async open(metadata: PostgresSessionMetadata): Promise<Session<PostgresSessionMetadata>> {
    this.assertOpen();
    if (metadata.storageVersion !== POSTGRES_STORAGE_VERSION) {
      throw new PostgresStorageVersionError(
        `Session ${metadata.id} storage version ${metadata.storageVersion} is not supported; expected ${POSTGRES_STORAGE_VERSION}`,
      );
    }
    const client = await this.options.pool.connect();
    try {
      await client.query("BEGIN");
      const row = await this.readSessionRow(client, metadata.id);
      if (row === undefined) throw new PostgresStorageError(`Unknown session: ${metadata.id}`);
      const canonical = metadataFromRow(row);
      const lease = await acquireWriterLease(client, this.tables, metadata.id, uuidv7(), this.leaseOptions.ttlMs);
      if (lease === undefined) throw new PostgresWriterLeaseActiveError(metadata.id);
      await client.query("COMMIT");
      return new StorageBackedSession(canonical, this.trackStorage(metadata.id, lease));
    } catch (error) {
      await rollbackQuietly(client);
      throw error;
    } finally {
      client.release();
    }
  }

  async list(): Promise<PostgresSessionMetadata[]> {
    this.assertOpen();
    const result = await this.options.pool.query<SessionRow>(`
      SELECT session_id, created_at_ms, storage_version, parent_session_id
      FROM ${this.tables.sessions}
      ORDER BY created_at_ms, session_id
    `);
    return result.rows.map(metadataFromRow);
  }

  async delete(metadata: PostgresSessionMetadata): Promise<void> {
    this.assertOpen();
    const client = await this.options.pool.connect();
    try {
      await client.query("BEGIN");
      const row = await this.readSessionRow(client, metadata.id);
      if (row === undefined) throw new PostgresStorageError(`Unknown session: ${metadata.id}`);
      metadataFromRow(row);
      const lease = await acquireWriterLease(client, this.tables, metadata.id, uuidv7(), this.leaseOptions.ttlMs);
      if (lease === undefined) throw new PostgresWriterLeaseActiveError(metadata.id);
      await client.query(`DELETE FROM ${this.tables.sessions} WHERE session_id = $1`, [metadata.id]);
      await client.query("COMMIT");
    } catch (error) {
      await rollbackQuietly(client);
      throw error;
    } finally {
      client.release();
    }
  }

  async deleteIdempotent(
    sessionId: string,
    requestId: string,
    expectedCursorEpoch: number,
  ): Promise<IdempotentSessionDeleteResult> {
    this.assertOpen();
    if (requestId.length < 1 || requestId.length > 128) throw new PostgresStorageError("session deletion request id is invalid");
    if (!Number.isSafeInteger(expectedCursorEpoch) || expectedCursorEpoch < 1) {
      throw new PostgresStorageError("session deletion cursor epoch is invalid");
    }
    const client = await this.options.pool.connect();
    try {
      await client.query("BEGIN");
      const replay = await client.query<{
        session_id: string; expected_cursor_epoch: string | number; result_json: IdempotentSessionDeleteResult;
      }>(`
        SELECT session_id, expected_cursor_epoch, result_json
        FROM ${this.tables.deletionRequests}
        WHERE request_id = $1
        FOR UPDATE
      `, [requestId]);
      const prior = replay.rows[0];
      if (prior !== undefined) {
        if (prior.session_id !== sessionId || safeInteger(prior.expected_cursor_epoch, "expected_cursor_epoch") !== expectedCursorEpoch) {
          throw new PostgresStorageError("session deletion request conflict");
        }
        await client.query("COMMIT");
        return prior.result_json;
      }

      const session = await client.query<SessionRow & { cursor_epoch: string | number }>(`
        SELECT session_id, created_at_ms, storage_version, parent_session_id, cursor_epoch
        FROM ${this.tables.sessions}
        WHERE session_id = $1
        FOR UPDATE
      `, [sessionId]);
      const row = session.rows[0];
      if (row === undefined) {
        throw new PostgresStorageError("agent_runtime_session_not_found");
      } else {
        metadataFromRow(row);
        if (safeInteger(row.cursor_epoch, "cursor_epoch") !== expectedCursorEpoch) {
          throw new PostgresStorageError("agent_runtime_session_delete_precondition_failed");
        }
        const active = await client.query(`
          SELECT operation_id FROM ${this.tables.operations}
          WHERE session_id = $1
            AND COALESCE(engine_state, '') NOT IN (
              'terminal','completed','cancelled','failed','suspended','suspended_manual'
            )
          LIMIT 1
        `, [sessionId]);
        if (active.rowCount !== 0) throw new PostgresStorageError("session deletion active run busy");
        const lease = await acquireWriterLease(client, this.tables, sessionId, uuidv7(), this.leaseOptions.ttlMs);
        if (lease === undefined) throw new PostgresWriterLeaseActiveError(sessionId);
        await client.query(`DELETE FROM ${this.tables.sessions} WHERE session_id = $1`, [sessionId]);
      }
      const result: IdempotentSessionDeleteResult = {
        session_id: sessionId,
        deleted: true,
        already_absent: false,
        request_id: requestId,
      };
      await client.query(`
        INSERT INTO ${this.tables.deletionRequests}
          (request_id, session_id, expected_cursor_epoch, result_json, retain_until)
        VALUES ($1, $2, $3, $4::jsonb, clock_timestamp() + interval '30 days')
      `, [requestId, sessionId, expectedCursorEpoch, JSON.stringify(result)]);
      await client.query("COMMIT");
      return result;
    } catch (error) {
      await rollbackQuietly(client);
      throw error;
    } finally {
      client.release();
    }
  }

  async purgeExpiredDeletionRequests(limit = 500): Promise<number> {
    this.assertOpen();
    if (!Number.isSafeInteger(limit) || limit < 1 || limit > 5000) {
      throw new PostgresStorageError("session deletion purge limit is invalid");
    }
    const result = await this.options.pool.query(`
      DELETE FROM ${this.tables.deletionRequests}
      WHERE request_id IN (
        SELECT request_id FROM ${this.tables.deletionRequests}
        WHERE retain_until < clock_timestamp()
        ORDER BY retain_until, request_id
        LIMIT $1
      )
    `, [limit]);
    return result.rowCount ?? 0;
  }

  async fork(
    source: PostgresSessionMetadata,
    options: ForkOptions & SessionCreateOptions,
  ): Promise<Session<PostgresSessionMetadata>> {
    this.assertOpen();
    const sourceStorage = [...this.activeStorages].find((storage) => storage.sessionId === source.id);
    if (sourceStorage !== undefined) {
      return sourceStorage.runAfterAdmitted(() => this.forkAtBoundary(source, options));
    }
    return this.forkAtBoundary(source, options);
  }

  private async forkAtBoundary(
    source: PostgresSessionMetadata,
    options: ForkOptions & SessionCreateOptions,
  ): Promise<Session<PostgresSessionMetadata>> {
    const createdAt = this.options.now?.() ?? Date.now();
    const id = options.id ?? uuidv7(createdAt);
    const client = await this.options.pool.connect();
    try {
      await client.query("BEGIN ISOLATION LEVEL REPEATABLE READ");
      const sourceRow = await this.readSessionRow(client, source.id);
      if (sourceRow === undefined) throw new PostgresStorageError(`Unknown session: ${source.id}`);
      metadataFromRow(sourceRow);
      const snapshot = await loadProjectionSnapshot(client, this.tables, source.id);
      const sourceEntries = new Map(snapshot.entries.map((entry) => [entry.id, entry]));
      const sourceRegisters = new Map(
        snapshot.registers.map((register) => [registerKey(register.namespace, register.key), register]),
      );
      const sourceLeaves = snapshot.registers.filter((register) => register.namespace === "lane.leaf");
      const sourceLeafKeys = new Set(sourceLeaves.map((register) => register.key));
      if (!sourceLeafKeys.has("main")) throw new PostgresStorageError("Source session is missing main lane");
      for (const leaf of sourceLeaves) {
        if (!sourceRegisters.has(registerKey("lane.state", leaf.key))) {
          throw new PostgresStorageError(`Source session lane ${JSON.stringify(leaf.key)} is missing lane.state`);
        }
        if (leaf.key !== "main" && !sourceRegisters.has(registerKey("lane.config", leaf.key))) {
          throw new PostgresStorageError(`Source session lane ${JSON.stringify(leaf.key)} is missing lane.config`);
        }
        if (leaf.value !== null && !sourceEntries.has(leaf.value as string)) {
          throw new PostgresStorageError(`Source session lane ${JSON.stringify(leaf.key)} has an unknown leaf`);
        }
      }

      const copiedEntryIds = new Set<string>();
      const destinationLeaves = new Map<string, string | null>();
      if (options.scope === "tree") {
        for (const entryId of sourceEntries.keys()) copiedEntryIds.add(entryId);
        for (const leaf of sourceLeaves) destinationLeaves.set(leaf.key, leaf.value as string | null);
      } else {
        const mainLeaf = sourceRegisters.get(registerKey("lane.leaf", "main"));
        if (mainLeaf === undefined) throw new PostgresStorageError("Source session is missing main lane");
        const requested = options.entryId ?? (mainLeaf.value as string | null);
        let leaf = requested;
        if (requested !== null) {
          const target = sourceEntries.get(requested);
          if (target === undefined) throw new PostgresStorageError(`Unknown fork entry: ${requested}`);
          if (options.position === "before") leaf = target.parentId;
        }
        let entryId = leaf;
        while (entryId !== null) {
          const entry = sourceEntries.get(entryId);
          if (entry === undefined) throw new PostgresStorageError(`Corrupt source branch: missing parent ${entryId}`);
          copiedEntryIds.add(entryId);
          entryId = entry.parentId;
        }
        destinationLeaves.set("main", leaf);
      }

      const copiedEntries = snapshot.entries.filter((entry) => copiedEntryIds.has(entry.id));
      await client.query(`
        INSERT INTO ${this.tables.sessions}
          (session_id, created_at_ms, storage_version, parent_session_id, next_seq, cursor_epoch, next_event_seq)
        VALUES ($1, $2, $3, $4, 1, 1, 1)
      `, [id, createdAt, POSTGRES_STORAGE_VERSION, source.id]);
      await client.query(`
        INSERT INTO ${this.tables.stats} (session_id, message_count, usage, updated_seq)
        VALUES ($1, 0, $2::jsonb, 0)
      `, [id, JSON.stringify(zeroUsage())]);

      let nextSeq = 1;
      for (const entry of copiedEntries) {
        await client.query(`
          INSERT INTO ${this.tables.entries}
            (session_id, id, seq, parent_id, timestamp_ms, entry_type, custom_type, payload)
          VALUES ($1, $2, $3, $4, $5, $6, $7, $8::jsonb)
        `, [
          id,
          entry.id,
          entry.seq,
          entry.parentId,
          entry.timestamp,
          entry.type,
          entry.customType ?? null,
          JSON.stringify(entryPayload(entry)),
        ]);
        nextSeq = Math.max(nextSeq, entry.seq + 1);
      }

      const destinationRegisters: Array<{ namespace: RegisterNamespace; key: string; value: Register["value"] }> = [];
      for (const [lane, leaf] of destinationLeaves) {
        const config = sourceRegisters.get(registerKey("lane.config", lane));
        if (config !== undefined) destinationRegisters.push({ namespace: "lane.config", key: lane, value: config.value });
        destinationRegisters.push({ namespace: "lane.leaf", key: lane, value: leaf });
        destinationRegisters.push({
          namespace: "lane.state",
          key: lane,
          value: { currentOperationId: null, pendingNextRun: [] },
        });
      }
      for (const register of snapshot.registers) {
        if (
          register.namespace === "fact.name" ||
          register.namespace === "fact.custom" ||
          (register.namespace === "fact.label" && copiedEntryIds.has(register.key))
        ) {
          destinationRegisters.push({ namespace: register.namespace, key: register.key, value: register.value });
        }
      }
      for (const register of destinationRegisters) {
        await client.query(`
          INSERT INTO ${this.tables.registers} (session_id, namespace, register_key, value, seq)
          VALUES ($1, $2, $3, $4::jsonb, $5)
        `, [id, register.namespace, register.key, JSON.stringify(register.value), nextSeq]);
        nextSeq += 1;
      }
      await client.query(`UPDATE ${this.tables.sessions} SET next_seq = $2 WHERE session_id = $1`, [id, nextSeq]);
      await rebuildCanonicalProjections(client, this.tables, id);
      const lease = await acquireWriterLease(client, this.tables, id, uuidv7(createdAt), this.leaseOptions.ttlMs);
      if (lease === undefined) throw new PostgresWriterLeaseActiveError(id);
      await client.query("COMMIT");
      const metadata: PostgresSessionMetadata = {
        id,
        createdAt,
        storageVersion: POSTGRES_STORAGE_VERSION,
        parentSessionId: source.id,
      };
      return new StorageBackedSession(metadata, this.trackStorage(id, lease));
    } catch (error) {
      await rollbackQuietly(client);
      throw error;
    } finally {
      client.release();
    }
  }

  async rebuildProjections(metadata: PostgresSessionMetadata): Promise<number> {
    this.assertOpen();
    const client = await this.options.pool.connect();
    try {
      await client.query("BEGIN");
      const row = await this.readSessionRow(client, metadata.id);
      if (row === undefined) throw new PostgresStorageError(`Unknown session: ${metadata.id}`);
      metadataFromRow(row);
      const lease = await acquireWriterLease(client, this.tables, metadata.id, uuidv7(), this.leaseOptions.ttlMs);
      if (lease === undefined) throw new PostgresWriterLeaseActiveError(metadata.id);
      await client.query(`DELETE FROM ${this.tables.operations} WHERE session_id = $1`, [metadata.id]);
      await client.query(`DELETE FROM ${this.tables.events} WHERE session_id = $1`, [metadata.id]);
      const epochResult = await client.query<{ cursor_epoch: string | number }>(`
        UPDATE ${this.tables.sessions}
        SET cursor_epoch = cursor_epoch + 1, next_event_seq = 1
        WHERE session_id = $1
        RETURNING cursor_epoch
      `, [metadata.id]);
      await rebuildCanonicalProjections(client, this.tables, metadata.id);
      const snapshot = await loadProjectionSnapshot(client, this.tables, metadata.id);
      for (const projection of this.options.projections ?? []) {
        if (projection.rebuild !== undefined) {
          await applyProjectionMutations(client, this.tables, metadata.id, await projection.rebuild(snapshot));
        }
      }
      await client.query(
        `DELETE FROM ${this.tables.leases} WHERE session_id = $1 AND owner_id = $2 AND fence = $3`,
        [metadata.id, lease.ownerId, lease.fence],
      );
      await client.query("COMMIT");
      const epoch = epochResult.rows[0]?.cursor_epoch;
      if (epoch === undefined) throw new PostgresStorageError(`Unknown session: ${metadata.id}`);
      return safeInteger(epoch, "cursor_epoch");
    } catch (error) {
      await rollbackQuietly(client);
      throw error;
    } finally {
      client.release();
    }
  }

  close(): Promise<void> {
    if (this.closePromise !== undefined) return this.closePromise;
    this.closed = true;
    this.closePromise = Promise.all([...this.activeStorages].map((storage) => storage.close())).then(() => undefined);
    return this.closePromise;
  }

  async [Symbol.asyncDispose](): Promise<void> {
    await this.close();
  }

  private async insertInitialSession(
    client: PoolClient,
    id: string,
    createdAt: number,
    parentSessionId: string | undefined,
  ): Promise<void> {
    await client.query(`
      INSERT INTO ${this.tables.sessions}
        (session_id, created_at_ms, storage_version, parent_session_id, next_seq, cursor_epoch, next_event_seq)
      VALUES ($1, $2, $3, $4, 3, 1, 1)
    `, [id, createdAt, POSTGRES_STORAGE_VERSION, parentSessionId ?? null]);
    await client.query(`
      INSERT INTO ${this.tables.stats} (session_id, message_count, usage, updated_seq)
      VALUES ($1, 0, $2::jsonb, 0)
    `, [id, JSON.stringify(zeroUsage())]);
    await client.query(`
      INSERT INTO ${this.tables.registers} (session_id, namespace, register_key, value, seq)
      VALUES
        ($1, 'lane.leaf', 'main', 'null'::jsonb, 1),
        ($1, 'lane.state', 'main', $2::jsonb, 2)
    `, [id, JSON.stringify({ currentOperationId: null, pendingNextRun: [] })]);
  }

  private async readSessionRow(client: PoolClient, sessionId: string): Promise<SessionRow | undefined> {
    const result = await client.query<SessionRow>(`
      SELECT session_id, created_at_ms, storage_version, parent_session_id
      FROM ${this.tables.sessions}
      WHERE session_id = $1
      FOR UPDATE
    `, [sessionId]);
    return result.rows[0];
  }

  private trackStorage(
    sessionId: string,
    lease: { ownerId: string; fence: number },
  ): PostgresStorage {
    let storage: PostgresStorage;
    storage = new PostgresStorage({
      pool: this.options.pool,
      tables: this.tables,
      sessionId,
      lease,
      leaseOptions: this.leaseOptions,
      projections: this.options.projections ?? [],
      ...(this.options.beforeLeaseHeartbeat === undefined
        ? {}
        : { beforeLeaseHeartbeat: this.options.beforeLeaseHeartbeat }),
      onClose: () => this.activeStorages.delete(storage),
    });
    this.activeStorages.add(storage);
    return storage;
  }

  private assertOpen(): void {
    if (this.closed) throw new PostgresStorageError("PostgreSQL session repository is closed");
  }
}
