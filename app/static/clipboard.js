'use strict';

// Prefer the modern API on HTTPS; retain a user-initiated fallback for HTTP LANs.
async function copyText(text, env = window) {
  if (env.isSecureContext && env.navigator.clipboard?.writeText) {
    try {
      await env.navigator.clipboard.writeText(text);
      return true;
    } catch (_) {
      // Clipboard permissions vary by browser. Try the legacy selection path.
    }
  }
  const doc = env.document;
  const previous = doc.activeElement;
  const selection = previous && typeof previous.selectionStart === 'number'
    ? [previous.selectionStart, previous.selectionEnd] : null;
  const buffer = doc.createElement('textarea');
  buffer.value = text;
  buffer.readOnly = true;
  buffer.className = 'clipboard-buffer';
  buffer.tabIndex = -1;
  buffer.setAttribute('aria-label', 'Copia temporanea del manifest');
  doc.body.appendChild(buffer);
  try {
    buffer.focus({preventScroll: true});
    buffer.select();
    buffer.setSelectionRange(0, text.length);
    return doc.execCommand('copy') === true;
  } catch (_) {
    return false;
  } finally {
    buffer.remove();
    previous?.focus({preventScroll: true});
    if (selection) previous.setSelectionRange(...selection);
  }
}

function buildManifestUrl(publicUrl, origin, addonPath) {
  return (publicUrl || origin).trim().replace(/\/+$/, '') + addonPath;
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = {copyText, buildManifestUrl};
}
