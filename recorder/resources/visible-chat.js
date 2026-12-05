// Snapshot only the public chat rows actually visible on the captured Kuaishou tab.
(() => {
  const panel = document.querySelector('#liveroom__sidebar .chat-history, .chat-history');
  if (!panel) return [];
  const clip = panel.getBoundingClientRect();
  const observed = Date.now();
  const rows = [];
  for (const cell of panel.querySelectorAll('.comment-cell:not(.system):not(.gift-comment)')) {
    const rect = cell.getBoundingClientRect();
    const x = (rect.left + rect.right) / 2;
    const y = (rect.top + rect.bottom) / 2;
    if (y <= clip.top || y >= clip.bottom || !cell.contains(document.elementFromPoint(x, y))) continue;
    const author = cell.querySelector('.username,.nickname,.user-name')?.innerText.trim().replace(/[:：]$/, '').trim();
    const comment = cell.querySelector('.comment');
    if (!author || !comment) continue;
    const content = comment.cloneNode(true);
    content.querySelectorAll('img').forEach(img => img.replaceWith(img.alt || ''));
    const text = content.textContent.trim().replace(/^[:：]\s*/, '');
    if (text) rows.push({at:observed, author, text});
  }
  return rows;
})()
