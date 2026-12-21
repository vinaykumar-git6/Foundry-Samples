#!/usr/bin/env node
'use strict';
// Builds the shareable Word copy of a guide written in the Markdown subset that ../ENTRA-SETUP.md uses:
// a "#" title, "##" and "###" headings, paragraphs, "- " and "1. " lists (indented sub-bullets, paragraphs and tables
// allowed), pipe tables, "> " callouts, "![alt](image.png)" and inline **bold**, *italic*, `code` and [links](url).
// A "<!-- widths: 20,30,50 -->" line before a table sets relative column widths. Code fences aren't supported.
//
// From oracle-mcp-apim: node tools/md-to-docx.js ENTRA-SETUP.md Oracle-MCP-Entra-Setup-Guide.docx
// Requires the docx package (npm install -g docx).

const fs = require('fs');
const path = require('path');

function loadDocx() {
  try {
    return require('docx');
  } catch {
    const root = require('child_process').execSync('npm root -g', { encoding: 'utf8' }).trim();
    return require(path.join(root, 'docx'));
  }
}
const {
  AlignmentType, BorderStyle, Bookmark, BookmarkEnd, BookmarkStart, Document, ExternalHyperlink, Footer, Header,
  HeadingLevel, ImageRun, InternalHyperlink, LevelFormat, Packer, PageNumber, Paragraph, ShadingType, Table, TableCell,
  TableLayoutType, TableRow, TextRun, WidthType,
} = loadDocx();

const [input, output] = process.argv.slice(2);
if (!input || !output) {
  console.error('Usage: node md-to-docx.js <guide.md> <guide.docx>');
  process.exit(1);
}
const baseDir = path.dirname(path.resolve(input));
const lines = fs.readFileSync(input, 'utf8').replace(/\r\n/g, '\n').split('\n');

const PAGE = { width: 11906, height: 16838, margin: 1134 };   // A4 with 2 cm margins, in DXA
const CONTENT = PAGE.width - 2 * PAGE.margin;
const MAX_IMAGE_HEIGHT = (PAGE.height - 2 * PAGE.margin) * 0.6;
const LIST_INDENT = 400;
const FONT = 'Arial';
const MONO = 'Consolas';
const WIDTHS = /^<!--\s*widths:\s*([\d,\s]+)-->$/;
const LIST_ITEM = /^(\d+\.|-) (.*)$/;
const dxaToPixels = dxa => Math.round(dxa / 1440 * 96);

const strip = text => text.replace(/\[([^\]]+)\]\([^)]+\)/g, '$1').replace(/[*`]/g, '');
const slug = text => strip(text).trim().toLowerCase().replace(/[^\w\- ]/g, '').replace(/ /g, '-');   // GitHub anchors
// Word bookmark names: letters, digits and underscores, starting with a letter, at most 40 characters.
const bookmarkFor = anchor => ('s_' + anchor.replace(/[^a-z0-9]/gi, '_')).slice(0, 40);
const splitRow = line => line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(cell => cell.trim());
const isSeparator = cells => cells.every(cell => /^:?-{3,}:?$/.test(cell));

// docx-js numbers every Bookmark 1, and Word drops duplicate bookmark IDs, so give each one its own ID.
const bookmarks = new Set();
const linkedAnchors = new Set();
function bookmark(name, children) {
  const mark = new Bookmark({ id: name, children });
  bookmarks.add(name);
  mark.start = new BookmarkStart(name, bookmarks.size);
  mark.end = new BookmarkEnd(bookmarks.size);
  return mark;
}

function internalLink(anchor, child) {
  linkedAnchors.add(anchor);
  return new InternalHyperlink({ anchor, children: [child] });
}

function inline(text, { size, bold } = {}) {
  const runs = [];
  const run = (value, extra = {}) => new TextRun({ text: value, font: FONT, size, bold, ...extra });
  const link = label => new TextRun({ text: label, style: 'Hyperlink', font: FONT, size, bold });
  const pattern = /(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\([^)]+\)|\*[^*\s][^*]*\*)/g;
  let last = 0;
  for (let match; (match = pattern.exec(text));) {
    if (match.index > last) runs.push(run(text.slice(last, match.index)));
    const token = match[0];
    if (token.startsWith('**')) runs.push(run(token.slice(2, -2), { bold: true }));
    else if (token.startsWith('`')) runs.push(run(token.slice(1, -1), { font: MONO }));
    else if (token.startsWith('[')) {
      const [, label, target] = token.match(/^\[([^\]]+)\]\(([^)]+)\)$/);
      if (/^https?:/.test(target)) runs.push(new ExternalHyperlink({ link: target, children: [link(label)] }));
      else if (target.startsWith('#')) runs.push(internalLink(bookmarkFor(target.slice(1)), link(label)));
      else runs.push(run(label));   // relative files travel with the document, so plain text
    } else runs.push(run(token.slice(1, -1), { italics: true }));
    last = pattern.lastIndex;
  }
  if (last < text.length) runs.push(run(text.slice(last)));
  return runs;
}

function table(rows, weights, indent = 0) {
  const available = CONTENT - indent;
  const columns = rows[0].length;
  const relative = weights && weights.length === columns ? weights : Array(columns).fill(1);
  const total = relative.reduce((sum, value) => sum + value, 0);
  const widths = relative.map(value => Math.floor(available * value / total));
  widths[columns - 1] += available - widths.reduce((sum, value) => sum + value, 0);
  const border = { style: BorderStyle.SINGLE, size: 4, color: 'BFBFBF' };
  const borders = { top: border, bottom: border, left: border, right: border };
  return new Table({
    width: { size: available, type: WidthType.DXA },
    columnWidths: widths,
    layout: TableLayoutType.FIXED,   // keep the widths; long URLs wrap inside their cells
    ...(indent ? { indent: { size: indent, type: WidthType.DXA } } : {}),
    rows: rows.map((cells, row) => new TableRow({
      tableHeader: row === 0,
      cantSplit: true,
      children: widths.map((width, column) => new TableCell({
        borders,
        width: { size: width, type: WidthType.DXA },
        margins: { top: 60, bottom: 60, left: 100, right: 100 },
        ...(row === 0 ? { shading: { fill: 'DCE6F2', type: ShadingType.CLEAR, color: 'auto' } } : {}),
        children: [new Paragraph({ children: inline(cells[column] || '', { size: 18, bold: row === 0 || undefined }) })],
      })),
    })),
  });
}

function image(file, alt) {
  const data = fs.readFileSync(path.join(baseDir, file));
  if (data.toString('ascii', 1, 4) !== 'PNG') throw new Error(`${file}: only PNG images are supported`);
  const ratio = data.readUInt32BE(20) / data.readUInt32BE(16);   // IHDR height / width
  let width = dxaToPixels(CONTENT);
  if (width * ratio > dxaToPixels(MAX_IMAGE_HEIGHT)) width = Math.round(dxaToPixels(MAX_IMAGE_HEIGHT) / ratio);
  return new Paragraph({
    alignment: AlignmentType.CENTER,
    spacing: { before: 120, after: 160 },
    children: [new ImageRun({
      type: 'png',
      data,
      transformation: { width, height: Math.round(width * ratio) },
      altText: { title: alt, description: alt, name: path.basename(file) },
    })],
  });
}

const callout = text => new Paragraph({
  children: inline(text),
  shading: { type: ShadingType.CLEAR, fill: 'FFF4E5', color: 'auto' },
  border: { left: { style: BorderStyle.SINGLE, size: 24, color: 'ED7D31', space: 8 } },
  indent: { left: 160, right: 120 },
  spacing: { before: 120, after: 160 },
});

const spacer = () => new Paragraph({ children: [], spacing: { after: 80 } });

function contents() {
  const headings = lines.filter(line => line.startsWith('## ')).map(line => line.slice(3));
  return [
    new Paragraph({
      spacing: { before: 240, after: 80 },
      children: [new TextRun({ text: 'Contents', bold: true, font: FONT, size: 24 })],
    }),
    ...headings.map(text => new Paragraph({
      indent: { left: 200 },
      spacing: { after: 40 },
      children: [internalLink(
        bookmarkFor(slug(text)),
        new TextRun({ text: strip(text), style: 'Hyperlink', font: FONT }),
      )],
    })),
  ];
}

// A list block: top-level items, each with indented sub-bullets, paragraphs and tables. After a blank line the list
// continues only if the next text is indented or is another top-level item.
function parseList(start) {
  const items = [];
  let index = start;
  let target = null;
  let afterBlank = false;
  let widths = null;
  while (index < lines.length) {
    const line = lines[index];
    if (!line.trim()) {
      let next = index + 1;
      while (next < lines.length && !lines[next].trim()) next++;
      if (next < lines.length && (/^\s{2,}\S/.test(lines[next]) || LIST_ITEM.test(lines[next]))) {
        afterBlank = true;
        index = next;
        continue;
      }
      break;
    }
    const top = line.match(LIST_ITEM);
    if (top) {
      target = { kind: top[1] === '-' ? 'bullet' : 'number', text: top[2], children: [] };
      items.push(target);
      afterBlank = false;
      index++;
      continue;
    }
    const indented = line.match(/^\s{2,}(.*)$/);
    if (!indented || !items.length) break;
    const content = indented[1];
    const item = items[items.length - 1];
    const widthMatch = content.match(WIDTHS);
    if (widthMatch) {
      widths = widthMatch[1].split(',').map(Number);
      index++;
      continue;
    }
    if (content.startsWith('|')) {
      const rows = [];
      for (; index < lines.length && /^\s*\|/.test(lines[index]); index++) {
        const cells = splitRow(lines[index]);
        if (!isSeparator(cells)) rows.push(cells);
      }
      item.children.push({ type: 'table', rows, widths });
      widths = null;
      target = null;
      afterBlank = false;
      continue;
    }
    const sub = content.match(/^- (.*)$/);
    if (sub) {
      target = { type: 'bullet', text: sub[1] };
      item.children.push(target);
    } else if (afterBlank || !target) {
      target = { type: 'para', text: content };
      item.children.push(target);
    } else {
      target.text += ' ' + content.trim();
    }
    afterBlank = false;
    index++;
  }
  return { items, next: index };
}

const body = [];
const numberedLists = [];
let title = '';
let contentsAdded = false;

function renderList(items) {
  let reference = null;   // each numbered list restarts at 1
  for (const item of items) {
    let numbering = { reference: 'bullets', level: 0 };
    if (item.kind === 'number') {
      if (!reference) {
        reference = `numbered-${numberedLists.length + 1}`;
        numberedLists.push(reference);
      }
      numbering = { reference, level: 0 };
    }
    body.push(new Paragraph({ numbering, spacing: { after: 60 }, children: inline(item.text) }));
    for (const child of item.children) {
      if (child.type === 'bullet') {
        body.push(new Paragraph({
          numbering: { reference: 'bullets', level: 1 }, spacing: { after: 40 }, children: inline(child.text),
        }));
      } else if (child.type === 'para') {
        body.push(new Paragraph({
          indent: { left: LIST_INDENT }, spacing: { before: 60, after: 80 }, children: inline(child.text),
        }));
      } else {
        body.push(table(child.rows, child.widths, LIST_INDENT), spacer());
      }
    }
  }
}

let widths = null;
for (let index = 0; index < lines.length;) {
  const line = lines[index];
  let match;
  if (!line.trim()) {
    index++;
  } else if ((match = line.match(WIDTHS))) {
    widths = match[1].split(',').map(Number);
    index++;
  } else if ((match = line.match(/^(#{1,3}) (.*)$/))) {
    if (match[1].length === 1) {
      title = strip(match[2]);
      body.push(new Paragraph({
        spacing: { after: 200 },
        border: { bottom: { style: BorderStyle.SINGLE, size: 12, color: '2E75B6', space: 6 } },
        children: [new TextRun({ text: title, bold: true, font: FONT, size: 36 })],
      }));
    } else {
      if (match[1].length === 2 && !contentsAdded) {
        body.push(...contents());
        contentsAdded = true;
      }
      body.push(new Paragraph({
        heading: match[1].length === 2 ? HeadingLevel.HEADING_1 : HeadingLevel.HEADING_2,
        children: [bookmark(bookmarkFor(slug(match[2])), inline(match[2]))],
      }));
    }
    index++;
  } else if ((match = line.match(/^!\[([^\]]*)\]\(([^)]+)\)\s*$/))) {
    body.push(image(match[2], match[1]));
    index++;
  } else if (line.startsWith('|')) {
    const rows = [];
    for (; index < lines.length && lines[index].startsWith('|'); index++) {
      const cells = splitRow(lines[index]);
      if (!isSeparator(cells)) rows.push(cells);
    }
    body.push(table(rows, widths), spacer());
    widths = null;
  } else if (line.startsWith('>')) {
    const parts = [];
    for (; index < lines.length && lines[index].startsWith('>'); index++) parts.push(lines[index].replace(/^>\s?/, ''));
    body.push(callout(parts.join(' ')));
  } else if (LIST_ITEM.test(line)) {
    const { items, next } = parseList(index);
    renderList(items);
    index = next;
  } else {
    const parts = [];
    const blockStart = /^(#{1,3} |\||>|!\[|<!--)/;
    for (; index < lines.length && lines[index].trim() && !blockStart.test(lines[index]) && !LIST_ITEM.test(lines[index]); index++) {
      parts.push(lines[index].trim());
    }
    let next = index;
    while (next < lines.length && !lines[next].trim()) next++;
    const introducesTable = next < lines.length && /^(\||<!--\s*widths)/.test(lines[next]);
    body.push(new Paragraph({ keepNext: introducesTable, spacing: { before: 60, after: 120 }, children: inline(parts.join(' ')) }));
  }
}

const missing = [...linkedAnchors].filter(anchor => !bookmarks.has(anchor));
if (missing.length) {
  console.error(`Links to missing headings: ${missing.join(', ')}`);
  process.exit(1);
}

const small = { font: FONT, size: 16, color: '7F7F7F' };
const doc = new Document({
  title,
  creator: '',
  lastModifiedBy: '',
  styles: {
    default: { document: { run: { font: FONT, size: 20 } } },
    paragraphStyles: [
      { id: 'Heading1', name: 'Heading 1', basedOn: 'Normal', next: 'Normal', quickFormat: true,
        run: { size: 28, bold: true, font: FONT, color: '1F1F1F' },
        paragraph: { spacing: { before: 320, after: 120 }, outlineLevel: 0, keepNext: true } },
      { id: 'Heading2', name: 'Heading 2', basedOn: 'Normal', next: 'Normal', quickFormat: true,
        run: { size: 23, bold: true, font: FONT, color: '1F1F1F' },
        paragraph: { spacing: { before: 240, after: 100 }, outlineLevel: 1, keepNext: true } },
    ],
  },
  numbering: {
    config: [
      { reference: 'bullets', levels: [
        { level: 0, format: LevelFormat.BULLET, text: '\u2022', alignment: AlignmentType.LEFT,
          style: { paragraph: { indent: { left: LIST_INDENT, hanging: 260 } } } },
        { level: 1, format: LevelFormat.BULLET, text: '\u2013', alignment: AlignmentType.LEFT,
          style: { paragraph: { indent: { left: LIST_INDENT + 360, hanging: 260 } } } },
      ] },
      ...numberedLists.map(reference => ({ reference, levels: [
        { level: 0, format: LevelFormat.DECIMAL, text: '%1.', alignment: AlignmentType.LEFT,
          style: { paragraph: { indent: { left: LIST_INDENT, hanging: 300 } } } },
      ] })),
    ],
  },
  sections: [{
    properties: {
      page: {
        size: { width: PAGE.width, height: PAGE.height },
        margin: { top: PAGE.margin, right: PAGE.margin, bottom: PAGE.margin, left: PAGE.margin },
      },
    },
    headers: {
      default: new Header({ children: [new Paragraph({
        alignment: AlignmentType.RIGHT, children: [new TextRun({ text: title, ...small })],
      })] }),
    },
    footers: {
      default: new Footer({ children: [new Paragraph({
        alignment: AlignmentType.CENTER,
        children: [new TextRun({ children: ['Page ', PageNumber.CURRENT, ' of ', PageNumber.TOTAL_PAGES], ...small })],
      })] }),
    },
    children: body,
  }],
});

Packer.toBuffer(doc).then(buffer => {
  fs.writeFileSync(output, buffer);
  console.log(`Created ${output}: ${body.length} blocks, ${numberedLists.length} numbered lists`);
});
