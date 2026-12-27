/**
 * Makes the final files of an edited video, in this browser: once complete, once only the sound without music. The app puts
 * the second sound under the same picture, checks both files and sets the loudness.
 */
import type {} from '@/headless/main'
import { call, type Opened } from './bridge'

interface Page extends Window {
  __botcontrolOutput?: (blob: Blob) => void
  __freecutProgress?: (p: { progress: number }) => void
  __botcontrolDone?: { ok: boolean; message: string }
}
const page = window as unknown as Page
/** A video without any sound is fine; a transition drawn without the graphics card looks the same. */
const HARMLESS = ['WEBGPU_TRANSITION_FALLBACK', 'NO_AUDIO_IN_MIX']

export async function finishPage(): Promise<void> {
  const id = decodeURIComponent(location.pathname.split('/')[3] ?? '')
  const text = document.createElement('p')
  const bar = document.createElement('progress')
  const link = document.createElement('a')
  bar.max = 100
  document.body.style.cssText = 'font:16px system-ui;background:#111;color:#ddd;max-width:36em;margin:15vh auto;padding:0 1em'
  bar.style.width = '100%'
  link.style.color = '#ffc94d'
  link.textContent = 'Back to the video'
  document.body.replaceChildren(text, bar, link)
  link.href = '/'
  try {
    text.textContent = 'Loading the video…'
    const data = await call<Opened & { music: string[] }>(`${id}?saved=1`)
    link.href = data.back
    document.title = data.title
    const { width, height, fps } = data.project.metadata
    // Everything is loaded first, so a missing file stops here instead of leaving a hole in the video.
    const media = await Promise.all(
      data.media.map(async ({ id: mediaId, url, metadata }) => {
        const reply = await fetch(url)
        if (!reply.ok) throw new Error(`The file ${metadata.fileName} is missing.`)
        return { mediaId, url: URL.createObjectURL(await reply.blob()), metadata }
      }),
    )
    const make = async (label: string, project: Opened['project'], audioOnly: boolean): Promise<Blob> => {
      let output: Blob | null = null
      page.__botcontrolOutput = (blob) => {
        output = blob
      }
      page.__freecutProgress = (p) => {
        bar.value = p.progress
        text.textContent = `${label} ${Math.round(p.progress)} %. Keep this tab open and visible.`
      }
      const done = await window.freecut.renderProject({
        project,
        media,
        settings: audioOnly
          ? { mode: 'audio', codec: 'avc', container: 'wav', quality: 'high', resolution: { width, height }, fps }
          : {
              mode: 'video', codec: 'avc', audioCodec: 'aac', container: 'mp4', quality: 'high', resolution: { width, height }, fps,
              videoBitrate: 12_000_000, audioBitrate: 256_000,
            },
      })
      if (!output) throw new Error('The browser made no file.')
      const problem = done.warnings.find((w) => !HARMLESS.includes(w.code))
      if (problem) throw new Error(problem.message)
      return output
    }
    const full = await make('Making the video:', data.project, false)
    text.textContent = 'Sending the video to the app…'
    await call(`${id}/export?version=${data.version}&part=full`, full, false)
    if (data.music.length) {
      const quiet = structuredClone(data.project)
      const muted = new Set(data.music)
      for (const track of quiet.timeline?.tracks ?? []) if (muted.has(track.id)) Object.assign(track, { muted: true })
      if (quiet.timeline) quiet.timeline.items = quiet.timeline.items.filter((i) => !muted.has(i.trackId))
      const sound = await make('Making the sound without music:', quiet, true)
      await call(`${id}/export?version=${data.version}&part=nomusic`, sound, false)
    }
    text.textContent = 'Checking the files and setting the loudness…'
    const result = await call<{ message: string }>(`${id}/finish?version=${data.version}`, '{}')
    bar.value = 100
    text.textContent = result.message
    page.__botcontrolDone = { ok: true, message: result.message }
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error)
    text.textContent = `The video was not finished. ${message}`
    page.__botcontrolDone = { ok: false, message }
  }
}
