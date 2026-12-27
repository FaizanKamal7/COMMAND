/**
 * Connects FreeCut to the app that serves it. FreeCut keeps its files in a folder the user picks; here that folder is the
 * browser's private storage, filled from the app when the page opens. Saving sends the project back to the app.
 */
import type { Project } from '@/types/project'
import type { MediaMetadata } from '@/types/storage'
import { getProject } from '@/infrastructure/storage/workspace-fs/projects'
import { getMedia } from '@/infrastructure/storage/workspace-fs/media'
import { readMediaSource } from '@/infrastructure/storage/workspace-fs/media-source'

export interface Opened {
  project: Project
  media: { id: string; url: string; metadata: MediaMetadata }[]
  version: number
  title: string
  back: string
}

let opened: Opened | null = null
const known = new Set<string>()

export async function call<T>(path: string, body?: BodyInit, json = true): Promise<T> {
  const reply = await fetch(`/api/editor/${path}`, {
    method: body === undefined ? 'GET' : 'POST',
    headers: body === undefined ? {} : { 'X-App': '1', ...(json ? { 'Content-Type': 'application/json' } : {}) },
    body,
  }).catch(() => {
    throw new Error('The app is not running. Start it again, then save.')
  })
  const data = await reply.json().catch(() => ({}))
  if (!reply.ok) {
    throw new Error(typeof data.detail === 'string' ? data.detail : 'The app did not accept this.')
  }
  return data as T
}

export function showMessage(text: string): void {
  const box = document.createElement('p')
  box.style.cssText = 'font:16px system-ui;max-width:36em;margin:15vh auto;padding:0 1em;color:#ddd'
  box.textContent = text
  document.body.style.background = '#111'
  document.body.replaceChildren(box)
}

async function write(dir: FileSystemDirectoryHandle, name: string, data: Blob | string): Promise<void> {
  const stream = await (await dir.getFileHandle(name, { create: true })).createWritable()
  await stream.write(data)
  await stream.close()
}

/** Remove the copies of other videos, unless another tab has them open. */
async function tidy(home: FileSystemDirectoryHandle, keep: string): Promise<void> {
  for await (const name of home.keys()) {
    if (name === keep) continue
    await navigator.locks.request(`botcontrol-${name}`, { ifAvailable: true }, async (lock) => {
      if (lock) await home.removeEntry(name, { recursive: true }).catch(() => undefined)
    })
  }
}

let opening: Promise<FileSystemDirectoryHandle> | null = null

export function openFromApp(): Promise<FileSystemDirectoryHandle> {
  opening ??= load().catch((error: unknown) => {
    showMessage(`The video could not be opened. ${error instanceof Error ? error.message : ''}`)
    return new Promise<FileSystemDirectoryHandle>(() => undefined)
  })
  return opening
}

async function load(): Promise<FileSystemDirectoryHandle> {
  const id = decodeURIComponent(location.pathname.split('/')[2] ?? '')
  const free = await new Promise<boolean>((resolve) => {
    // Held as long as this tab is open.
    void navigator.locks.request(`botcontrol-${id}`, { ifAvailable: true }, (lock) => {
      resolve(lock !== null)
      return lock ? new Promise(() => undefined) : undefined
    })
  })
  if (!free) throw new Error('It is already open in another tab.')
  opened = await call<Opened>(id)
  document.title = opened.title
  const home = await (await navigator.storage.getDirectory()).getDirectoryHandle('botcontrol', { create: true })
  await tidy(home, id)
  const root = await home.getDirectoryHandle(id, { create: true })
  await root.removeEntry('projects', { recursive: true }).catch(() => undefined)
  const folder = await (await root.getDirectoryHandle('projects', { create: true })).getDirectoryHandle(id, { create: true })
  const shelf = await root.getDirectoryHandle('media', { create: true })
  await Promise.all(
    opened.media.map(async ({ id: mediaId, url, metadata }) => {
      known.add(mediaId)
      const dir = await shelf.getDirectoryHandle(mediaId, { create: true })
      const have = await dir.getFileHandle(metadata.fileName).then(async (h) => (await h.getFile()).size, () => -1)
      if (have !== metadata.fileSize) {
        const reply = await fetch(url)
        if (!reply.ok) throw new Error(`The file ${metadata.fileName} is missing.`)
        await write(dir, metadata.fileName, await reply.blob())
      }
      await write(dir, 'metadata.json', JSON.stringify(metadata))
    }),
  )
  const links = { version: '1.0', mediaIds: opened.media.map((m) => ({ id: m.id, addedAt: m.metadata.createdAt })) }
  await write(folder, 'media-links.json', JSON.stringify(links))
  await write(folder, 'project.json', JSON.stringify(opened.project))
  return root
}

function usedMedia(project: Project): string[] {
  const lists = [project.timeline?.items ?? [], ...(project.timeline?.compositions ?? []).map((c) => c.items ?? [])]
  return [...new Set(lists.flat().flatMap((item) => (item.mediaId ? [item.mediaId] : [])))]
}

/** Send the saved project to the app. A normal save makes a new version there; an automatic one only updates the draft. */
export async function saveToApp(projectId: string, draft = false): Promise<void> {
  if (!opened) return
  const project = await getProject(projectId)
  if (!project) throw new Error('The project is missing in the browser.')
  for (const mediaId of usedMedia(project)) {
    if (known.has(mediaId)) continue
    const metadata = await getMedia(mediaId)
    const { mediaLibraryService } = await import('@/features/media-library/services/media-library-service')
    const file = (await readMediaSource(mediaId)) ?? (await mediaLibraryService.getMediaFile(mediaId))
    if (!metadata || !file) throw new Error('A file you added cannot be read any more. Add it again.')
    const query = new URLSearchParams({ media_id: mediaId, name: metadata.fileName })
    await call(`${projectId}/media?${query}`, file, false)
    known.add(mediaId)
  }
  const saved = await call<{ version: number; reload: boolean }>(
    `${projectId}/save`,
    JSON.stringify({ project, base: opened.version, draft }),
  )
  opened.version = saved.version
  // The app changed something too: it copied a corrected word to the other words of the same caption.
  if (saved.reload) location.reload()
}

export function leave(): void {
  location.href = opened?.back ?? '/'
}

export function finish(projectId: string): void {
  location.href = `/editor/finish/${projectId}`
}
