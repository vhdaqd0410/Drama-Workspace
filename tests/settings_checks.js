// 只用 Node 内置模块模拟设置数据和网络，不访问用户目录或真实服务。
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const mode = {value: 'auto'};
const network = [];
const ui = vm.createContext({
  document: {addEventListener() {}, createElement() { throw Error('自动创建不应挂载弹窗'); }},
  $: id => id === 'dtMode' ? mode : null,
  api: (method, url) => new Promise(resolve => network.push({method, url, resolve})),
  toast() {},
});
ui.window = ui;
for (const script of ['team.js', 'delivery-template-picker.js']) {
  const file = path.join(__dirname, '..', 'static', 'js', script);
  vm.runInContext(fs.readFileSync(file, 'utf8'), ui, {filename: script});
}
ui.renderDeliveryTemplateRows = () => {};
const rows = [
  {departments: ['二部'], folder_name: '二部交片', versions: ['01单集版', '字幕文件']},
  {departments: [], folder_name: '000交付', versions: ['00成片', '4.字幕文件', '5.工程截图']},
  {departments: ['五部'], source: 'D:/旧目录', exists: false, suggest: 'D:/原模板'}
];
ui.loadDeliveryTemplates(rows, [], {});
assert.equal(ui.dtIssue(), null);
assert.equal(ui.dtDirty(), false);
assert.equal(ui.dtCurrent().folder_name, '000交付');
ui.dtCurrent().versions.push({name: 'SRT', enabled: true});
assert.match(ui.dtIssue().text, /SRT/);
ui.dtCurrent().versions.at(-1).enabled = false;
assert.equal(ui.dtIssue(), null);
assert.equal(ui.dtBody().delivery_templates[1].versions.at(-1).enabled, false);
mode.value = 'ask';
assert(ui.dtBody().delivery_template_prompt);
assert(ui.dtDirty());
ui.dtToggle(2);
ui.dtResetDraft();
assert.equal(ui.dtCurrent().suggest, 'D:/原模板');
assert.equal(mode.value, 'auto');
assert.equal(ui.dtDirty(), false);
ui.dtToggle(0);
ui.dtCurrent().departments = [];
assert.match(ui.dtIssue().text, /通用模板/);
ui.dtCurrent().departments = ['二部'];
ui.dtCurrent().folder_name = '../目录';
assert.equal(ui.dtIssue().id, 'dtRoot');
ui.dtCurrent().folder_name = '成片';
ui.dtCurrent().versions.forEach(v => v.enabled = false);
assert.match(ui.dtIssue().text, /勾选/);
assert(!('source' in ui.dtBody().delivery_templates[0]));
assert(!('suggest' in ui.dtBody().delivery_templates[2]));
assert.equal(rows[1].versions.length, 3);

(async () => {
  const first = ui.pickDeliveryTemplate('测试甲');
  const second = ui.pickDeliveryTemplate('测试乙');
  assert.equal(await first, null);
  assert(network.every(r => r.method === 'GET'));
  network[0].resolve({ok: true, auto_choice: 'tree:first'});
  network[1].resolve({ok: true, auto_choice: 'tree:second'});
  assert.equal(await second, 'tree:second');
  console.log('Settings draft validation, undo and automatic template choice passed');
})().catch(e => { console.error(e); process.exitCode = 1; });
