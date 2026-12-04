function escapePdfText(text: string): string {
  return text
    .replace(/[^\x20-\x7E]/g, ' ')
    .replace(/\\/g, '\\\\')
    .replace(/\(/g, '\\(')
    .replace(/\)/g, '\\)');
}

function wrapLine(text: string, maxChars = 84): string[] {
  const words = text.split(/\s+/).filter(Boolean);
  const lines: string[] = [];
  let current = '';
  for (const w of words) {
    if (!current) {
      current = w;
    } else if (current.length + 1 + w.length <= maxChars) {
      current += ' ' + w;
    } else {
      lines.push(current);
      current = w;
    }
  }
  if (current) lines.push(current);
  return lines.length > 0 ? lines : [''];
}

export function generateSimplePdfBuffer(title: string, paragraphs: string[]): Buffer {
  const allLines: string[] = [title, '='.repeat(Math.min(72, title.length)), ''];
  for (const p of paragraphs) {
    for (const rawLine of p.split('\n')) {
      if (!rawLine.trim()) {
        allLines.push('');
      } else {
        allLines.push(...wrapLine(rawLine, 84));
      }
    }
  }

  const linesPerPage = 48;
  const pages: string[][] = [];
  for (let i = 0; i < allLines.length; i += linesPerPage) {
    pages.push(allLines.slice(i, i + linesPerPage));
  }
  if (pages.length === 0) pages.push([title]);

  const objects: string[] = [];
  // 1: Catalog, 2: Pages, 3: Font
  const pageObjectIds: number[] = [];
  const nextObjStart = 4;

  for (let pIdx = 0; pIdx < pages.length; pIdx++) {
    const pageObjId = nextObjStart + pIdx * 2;
    const contentObjId = pageObjId + 1;
    pageObjectIds.push(pageObjId);

    const streamLines = ['BT', '/F1 10 Tf', '50 755 Td', '14 TL'];
    pages[pIdx].forEach((line, idx) => {
      const safe = escapePdfText(line);
      if (idx === 0) {
        streamLines.push(`(${safe}) Tj`);
      } else {
        streamLines.push(`T* (${safe}) Tj`);
      }
    });
    streamLines.push('ET');
    const stream = streamLines.join('\n');

    objects[pageObjId] =
      `${pageObjId} 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents ${contentObjId} 0 R >>\nendobj\n`;
    objects[contentObjId] =
      `${contentObjId} 0 obj\n<< /Length ${Buffer.byteLength(stream, 'utf8')} >>\nstream\n${stream}\nendstream\nendobj\n`;
  }

  objects[1] = '1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n';
  objects[2] = `2 0 obj\n<< /Type /Pages /Kids [${pageObjectIds.map((id) => `${id} 0 R`).join(' ')}] /Count ${pageObjectIds.length} >>\nendobj\n`;
  objects[3] = '3 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n';

  let pdf = '%PDF-1.4\n';
  const offsets: number[] = [0];
  for (let id = 1; id < objects.length; id++) {
    offsets[id] = Buffer.byteLength(pdf, 'utf8');
    pdf += objects[id];
  }

  const xrefOffset = Buffer.byteLength(pdf, 'utf8');
  pdf += `xref\n0 ${objects.length}\n`;
  pdf += '0000000000 65535 f \n';
  for (let id = 1; id < objects.length; id++) {
    pdf += `${String(offsets[id]).padStart(10, '0')} 00000 n \n`;
  }
  pdf += `trailer\n<< /Size ${objects.length} /Root 1 0 R >>\nstartxref\n${xrefOffset}\n%%EOF\n`;

  return Buffer.from(pdf, 'utf8');
}
