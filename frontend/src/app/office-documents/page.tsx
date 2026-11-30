'use client';

import dynamic from 'next/dynamic';
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ComponentProps,
} from 'react';
import type { ExplorerConfig } from '@brftech/filex-react';
import { Main } from '@/components/layout/main';
import { Button } from '@/components/ui/button';
import { ApiRequestError } from "@/lib/api";
import { getFilexCredential } from "@/lib/hospital-api";
import { useAuth } from '@/lib/auth-context';

type FileManagerProps = ComponentProps<
  typeof import('@brftech/filex-react').FileManager
>;

const FileManager = dynamic<FileManagerProps>(
  () => import('@brftech/filex-react').then((module) => module.FileManager),
  { ssr: false, loading: () => <p role="status">正在加载文档管理…</p> },
);

const unavailableMessage = '暂时无法连接办公文档服务，请稍后重试。';
const expiredMessage = '办公文档凭据已失效或缺少访问权限，请联系管理员。';

type WorkspaceState =
  | { phase: 'loading' }
  | { phase: 'error'; message: string }
  | { phase: 'ready'; config: ExplorerConfig };

class FilexCredentialRejected extends Error {}

async function requestFilex(url: string, token: string, signal: AbortSignal) {
  const response = await fetch(url, {
    headers: { Authorization: `Bearer ${token}` },
    credentials: 'omit',
    cache: 'no-store',
    redirect: 'error',
    signal,
  });
  if (response.status === 401 || response.status === 403)
    throw new FilexCredentialRejected();
  if (!response.ok) throw new Error('xFile request failed');
  return response;
}

function credentialErrorMessage(error: unknown) {
  if (error instanceof FilexCredentialRejected) return expiredMessage;
  if (error instanceof ApiRequestError) {
    if (error.status === 404) return '尚未开通办公文档管理，请联系管理员。';
    if (error.status === 401)
      return '登录已失效，请重新登录后再打开办公文档管理。';
    if (error.status === 403)
      return '当前账号无法使用办公文档管理，请联系管理员。';
  }
  return unavailableMessage;
}

function OfficeDocumentsWorkspace() {
  const [state, setState] = useState<WorkspaceState>({ phase: 'loading' });
  const [notice, setNotice] = useState('');
  const [attempt, setAttempt] = useState(0);
  const session = useRef<{
    apiBase: string;
    token: string;
    signal: AbortSignal;
    checking: boolean;
  } | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    const { protocol, hostname } = window.location;
    const port = process.env.NODE_ENV === 'development' ? 5173 : 8134;
    const apiBase = `${protocol}//${hostname}:${port}`;

    async function connect() {
      try {
        const { token } = await getFilexCredential(signal);
        if (signal.aborted) return;
        await requestFilex(`${apiBase}/api/auth/me`, token, signal);
        if (signal.aborted) return;
        session.current = { apiBase, token, signal, checking: false };
        setState({
          phase: 'ready',
          config: {
            apiBase,
            auth: { kind: 'bearer', token },
            initialPath: '.console',
            folderConsole: {
              load: async () => {
                try {
                  const response = await requestFilex(
                    `${apiBase}/api/files/folder-console`, token, signal,
                  );
                  return await response.json();
                } catch (error) {
                  if (!signal.aborted && error instanceof FilexCredentialRejected) {
                    session.current = null;
                    setState({ phase: 'error', message: expiredMessage });
                  }
                  throw error;
                }
              },
            },
            locale: 'zh',
            callerKind: 'user',
            sideNav: true,
            connections: false,
            uiProfile: 'simple',
            pathPersist: 'none',
            rememberFolderView: false,
          },
        });
      } catch (error) {
        if (!signal.aborted)
          setState({ phase: 'error', message: credentialErrorMessage(error) });
      }
    }

    void connect();
    return () => {
      controller.abort();
      session.current = null;
    };
  }, [attempt]);

  const handleFileManagerError = useCallback(() => {
    const active = session.current;
    if (!active || active.signal.aborted || active.checking) return;
    active.checking = true;
    void requestFilex(
      `${active.apiBase}/api/auth/me`,
      active.token,
      active.signal,
    )
      .then(() => {
        if (!active.signal.aborted) setNotice('');
      })
      .catch((error: unknown) => {
        if (active.signal.aborted) return;
        if (error instanceof FilexCredentialRejected) {
          session.current = null;
          setState({ phase: 'error', message: expiredMessage });
          return;
        }
        setNotice(unavailableMessage);
      })
      .finally(() => {
        active.checking = false;
      });
  }, []);

  if (state.phase === 'loading') return <p role="status">正在连接办公文档…</p>;
  if (state.phase === 'error')
    return (
      <div className="rounded-lg border border-faint bg-white p-5">
        <p role="alert">{state.message}</p>
        <Button
          variant="outline"
          className="mt-3"
          onClick={() => {
            setNotice('');
            setState({ phase: 'loading' });
            setAttempt((value) => value + 1);
          }}
        >
          重新连接
        </Button>
      </div>
    );

  return (
    <section
      aria-label="文档列表"
      className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-lg border border-faint bg-white"
    >
      {notice ? (
        <p role="status" className="px-4 py-2 text-sm">
          {notice}
        </p>
      ) : null}
      <FileManager
        config={state.config}
        onError={handleFileManagerError}
        style={{ display: 'block', flex: 1, minHeight: 0 }}
      />
    </section>
  );
}

export default function OfficeDocumentsPage() {
  const { user } = useAuth();
  return (
    <Main fixed className="gap-2 px-5 py-4 xl:px-6 [&>*+*]:mt-0">
      <h1 className="shrink-0 text-lg font-semibold">办公文档管理</h1>
      {user ? (
        <OfficeDocumentsWorkspace key={user.user_id} />
      ) : (
        <p role="status">请登录后使用办公文档管理。</p>
      )}
    </Main>
  );
}
