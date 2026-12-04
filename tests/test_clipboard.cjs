const test = require('node:test');
const assert = require('node:assert/strict');
const {copyText, buildManifestUrl} = require('../app/static/clipboard.js');

const url = 'https://catalogo.example.test/addon/test-token/manifest.json';
function legacyEnv(result = true) {
  const state = {copied: '', removed: false, restored: false, selected: false};
  const previous = {selectionStart:2, selectionEnd:4, focus(){state.restored = true;},
    setSelectionRange(start,end){state.selection = [start,end];}};
  const buffer = {value:'', setAttribute(){}, focus(){}, select(){state.selected = true;},
    setSelectionRange(){}, remove(){state.removed = true;}};
  const document = {activeElement:previous, createElement(){return buffer;}, body:{appendChild(){}},
    execCommand(command){assert.equal(command,'copy'); if (result instanceof Error) throw result; if(result)state.copied=buffer.value; return result;}};
  return {state, env:{document, navigator:{}, isSecureContext:false}};
}
test('uses public HTTPS URL from a local HTTP panel', () => {
  assert.equal(buildManifestUrl('https://catalogo.example.test/', 'http://192.168.1.5:7010', '/addon/test-token/manifest.json'), url);
});
test('uses current HTTPS origin when public URL is empty', () => {
  assert.equal(buildManifestUrl('', 'https://catalogo.example.test', '/addon/test-token/manifest.json'), url);
});
test('retains a configured reverse proxy subpath', () => {
  assert.equal(buildManifestUrl('https://example.test/catalog///', 'http://localhost', '/addon/a/manifest.json'), 'https://example.test/catalog/addon/a/manifest.json');
});
test('secure context writes the exact URL with Clipboard API', async () => {
  let written;
  assert.equal(await copyText(url, {isSecureContext:true,navigator:{clipboard:{writeText:async text => {written=text;}}}}), true);
  assert.equal(written,url);
});
test('HTTP fallback selects and copies exact URL, cleans up and restores focus', async () => {
  const {env,state}=legacyEnv();
  assert.equal(await copyText(url,env),true);
  assert.equal(state.copied,url); assert.equal(state.selected,true);
  assert.equal(state.removed,true); assert.equal(state.restored,true); assert.deepEqual(state.selection,[2,4]);
});
test('Clipboard API permission rejection tries the selection fallback', async () => {
  const {env,state}=legacyEnv(); env.isSecureContext=true;
  env.navigator.clipboard={writeText:async()=>{throw new Error('Permission denied');}};
  assert.equal(await copyText(url,env),true); assert.equal(state.copied,url);
});
test('blocked fallback reports failure instead of claiming copied', async () => {
  const {env,state}=legacyEnv(false);
  assert.equal(await copyText(url,env),false); assert.equal(state.removed,true);
});
test('unsupported legacy API reports failure and still cleans up', async () => {
  const {env,state}=legacyEnv(new Error('Unsupported'));
  assert.equal(await copyText(url,env),false); assert.equal(state.removed,true); assert.equal(state.restored,true);
});
