// Finds names that are used but never defined or imported (e.g. a missing import),
// which the bundler does not catch.   node scripts/check-names.js
const fs = require('fs');
const path = require('path');
const parser = require('@babel/parser');
const traverse = require('@babel/traverse').default;

const GLOBALS = new Set(['require', 'module', 'exports', 'process', 'console', 'Promise', 'Object', 'Array', 'String', 'Number',
  'Boolean', 'Math', 'Date', 'JSON', 'Error', 'Set', 'Map', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval',
  'encodeURIComponent', 'decodeURIComponent', 'parseInt', 'parseFloat', 'isNaN', 'undefined', 'NaN', 'Infinity', 'fetch',
  'AbortController', 'XMLHttpRequest', 'URLSearchParams', 'RegExp', 'Symbol', 'Proxy', 'Reflect', 'globalThis', '__dirname', 'FormData', 'atob', 'btoa', '__DEV__']);

function files(dir) {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((d) => {
    const p = path.join(dir, d.name);
    if (d.isDirectory()) return files(p);
    return p.endsWith('.js') ? [p] : [];
  });
}

let bad = 0;
const root = path.join(__dirname, '..');
for (const f of [path.join(root, 'App.js'), ...files(path.join(root, 'src'))]) {
  const ast = parser.parse(fs.readFileSync(f, 'utf8'), { sourceType: 'module', plugins: ['jsx'] });
  traverse(ast, {
    ReferencedIdentifier(p) {
      const n = p.node.name;
      if (p.node.type === 'JSXIdentifier' && /^[a-z]/.test(n)) return;
      if (p.parentPath.isJSXMemberExpression() && p.parentPath.node.property === p.node) return;
      if (!p.scope.hasBinding(n) && !GLOBALS.has(n)) {
        bad += 1;
        console.log(`${path.relative(root, f)}:${p.node.loc.start.line}  '${n}' is not defined`);
      }
    },
  });
}
console.log(bad ? `\n${bad} problem(s).` : 'All names are defined.');
process.exit(bad ? 1 : 0);
