/** Stands in for the AI libraries (speech, music, picture analysis). They are left out of this build on purpose. */
const off = () => {
  throw new Error('This tool is not part of the app.')
}
export const env = { backends: { onnx: { wasm: {} } }, wasm: {} }
export const pipeline = off
export const Tensor = off
export const RawImage = { read: off, fromBlob: off }
export const TextStreamer = off
export const AutoProcessor = { from_pretrained: off }
export const AutoTokenizer = { from_pretrained: off }
export const AutoModel = { from_pretrained: off }
export const AutoModelForImageTextToText = { from_pretrained: off }
export const Gemma4ForConditionalGeneration = { from_pretrained: off }
export const CLIPTextModelWithProjection = { from_pretrained: off }
export const CLIPVisionModelWithProjection = { from_pretrained: off }
export const InferenceSession = { create: off }
export const KokoroTTS = { from_pretrained: off }
export default {}
