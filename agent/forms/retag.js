([wantLabel, wantKind, wantId]) => {
  const lab = (e) => {
    const al = e.getAttribute('aria-label'); if (al) return al;
    if (e.id) { const l = document.querySelector(`label[for="${CSS.escape(e.id)}"]`); if (l && l.innerText.trim()) return l.innerText; }
    const cl = e.closest('label'); if (cl && cl.innerText.trim()) return cl.innerText;
    let n = e.closest('div,fieldset');
    for (let i = 0; i < 3 && n; i++) { const lb = n.querySelector('label,legend,.text,[class*=application-label]'); if (lb && lb.innerText.trim()) return lb.innerText; n = n.parentElement; }
    return e.placeholder || e.name || '';
  };
  const norm = (t) => (t || '').replace(/\s+/g, ' ').trim().slice(0, 300);
  // A file input's own label often just says "Attach"; then the nearest section naming the document counts.
  const doc = /\br[eé]sum[eé]|\bcv\b|curriculum vitae|\bcover\b/i;
  const fileLab = (e) => {
    const own = norm(lab(e));
    if (own && (doc.test(own) || !/^(attach|upload|choose|browse|select|drop|drag|add|file)\b/i.test(own))) return own;
    const named = `${e.id} ${e.name}`.replace(/[_-]+/g, ' ');   // Greenhouse: id="cover_letter", labelled only "Attach"
    if (doc.test(named)) return norm(named);
    let n = e.closest('div,section,fieldset');
    for (let i = 0; i < 4 && n; i++) { const t = (n.innerText || '').slice(0, 120); if (doc.test(t)) return norm(t); n = n.parentElement; }
    return 'resume';
  };
  const byId = wantId && document.getElementById(wantId);
  if (byId) { window.__aa = (window.__aa || 0) + 1; byId.dataset.aa = String(window.__aa); return window.__aa; }
  for (const e of document.querySelectorAll('input, textarea, select')) {
    const tag = e.tagName.toLowerCase(), typ = (e.type || 'text').toLowerCase();
    const kind = typ === 'file' ? 'file' : tag === 'select' ? 'select' : tag === 'textarea' ? 'textarea'
      : ({ checkbox: 'checkbox', email: 'email', tel: 'tel', radio: 'radio' }[typ] || 'text');
    if (kind !== wantKind && !(wantKind === 'radio-group' && kind === 'radio')) continue;
    const L = wantKind === 'file' ? fileLab(e) : norm(lab(e));
    if (L === wantLabel || (wantKind === 'file' && (L.startsWith(wantLabel.slice(0, 20)) || wantLabel.startsWith(L.slice(0, 20))))) {
      window.__aa = (window.__aa || 0) + 1; e.dataset.aa = String(window.__aa); return window.__aa;
    }
  }
  return null;
}
