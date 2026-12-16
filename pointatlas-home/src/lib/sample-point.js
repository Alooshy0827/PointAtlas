// The photo is shown uncropped. Only a keyboard click uses the suggested point.
export function samplePoint(event, bounds, fallback) {
  if (event.detail === 0 || !bounds.width || !bounds.height) return { ...fallback }
  const clamp = n => Math.max(0, Math.min(1, n))
  return {
    x: clamp((event.clientX - bounds.left) / bounds.width),
    y: clamp((event.clientY - bounds.top) / bounds.height)
  }
}

// Camera preview uses object-fit: cover. Map through the cropped sides of the
// original frame, so tapping near an edge still identifies the correct object.
export function cameraPoint(event, bounds, videoWidth, videoHeight) {
  if (!(videoWidth > 0 && videoHeight > 0 && bounds.width > 0 && bounds.height > 0)) return null
  const scale = Math.max(bounds.width / videoWidth, bounds.height / videoHeight)
  const width = videoWidth * scale
  const height = videoHeight * scale
  return samplePoint(event, {
    left: bounds.left + (bounds.width - width) / 2,
    top: bounds.top + (bounds.height - height) / 2,
    width, height
  }, { x: .5, y: .5 })
}
