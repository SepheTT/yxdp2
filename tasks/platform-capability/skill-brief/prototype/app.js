/* Only local demonstration data. No authoring API or language understanding. */
const byId = id => document.getElementById(id);
let data;
let objectId = '';
let sourceId = 'undecided';
let resultId = '';
let similarId = '';
let exampleId = 'ppi';
let reviewSignature = '';
let customReview = false;
let isConfirmed = false;
const say = message => { byId('status').textContent = message; };
const find = (group, id) => data[group].find(item => item.id === id);

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function choices(container, items, name, selected, onChange) {
  byId(container).replaceChildren();
  items.forEach(item => {
    const label = element('label', undefined, 'choice');
    const radio = element('input');
    radio.type = 'radio'; radio.name = name; radio.value = item.id;
    radio.checked = item.id === selected;
    const copy = element('span');
    copy.append(element('strong', item.title), element('span', item.description, 'description'), element('span', item.example, 'example'));
    label.append(radio, copy);
    radio.addEventListener('change', () => onChange(item.id));
    byId(container).append(label);
  });
}

function invalidate() {
  if (!isConfirmed) return;
  isConfirmed = false;
  byId('confirmed').hidden = true;
  byId('confirm-review').disabled = false;
  byId('confirm-review').textContent = '确认这些要求（演示）';
  say('内容已修改，刚才的演示确认已失效。请重新核对后确认。');
}

function renderDependentChoices() {
  const sources = data.sources.filter(item => item.objects.includes(objectId));
  const results = data.results.filter(item => item.objects.includes(objectId));
  if (!sources.some(item => item.id === sourceId)) sourceId = 'undecided';
  if (!results.some(item => item.id === resultId)) resultId = results[0]?.id || '';
  choices('sources', sources, 'source', sourceId, id => { sourceId = id; invalidate(); });
  choices('results', results, 'result', resultId, id => { resultId = id; invalidate(); });
}

function selectObject(id) {
  objectId = id;
  similarId = '';
  byId('similar-note').textContent = '';
  renderDependentChoices();
  invalidate();
}

function choiceSummary() {
  return `你选的是：${find('objects', objectId).title}；${find('sources', sourceId).title}；${find('results', resultId).title}。` +
    (similarId ? ` 从「${find('skills', similarId).title}」演示项开始，未复制专业要求。` : '');
}

function showStep(step) {
  if (step > 1 && !objectId) {
    say('请先选择一个处理对象。');
    document.querySelector('[name="object"]')?.focus();
    return;
  }
  if (step === 3 && !byId('requirements').value.trim()) {
    showStep(2);
    byId('writing-error').hidden = false;
    byId('requirements').setAttribute('aria-invalid', 'true');
    byId('requirements').focus();
    say('请先写一点你的要求。提示里的各项不必逐个填写。');
    return;
  }
  if (step === 2) byId('writing-summary').textContent = choiceSummary();
  if (step === 3) prepareReview();
  document.querySelectorAll('.step-panel').forEach(panel => { panel.hidden = panel.id !== `step-${step}`; });
  document.querySelectorAll('[data-step]').forEach(button => {
    if (Number(button.dataset.step) === step) button.setAttribute('aria-current', 'step');
    else button.removeAttribute('aria-current');
  });
  byId(`heading-${step}`).focus();
}

function renderExample() {
  const example = find('examples', exampleId);
  byId('rough-text').textContent = example.rough;
  byId('detailed-text').textContent = example.detailed;
  byId('replace-question').hidden = true;
}

function applyExample() {
  byId('requirements').value = find('examples', exampleId).detailed;
  byId('replace-question').hidden = true;
  byId('writing-error').hidden = true;
  byId('requirements').removeAttribute('aria-invalid');
  invalidate();
  byId('requirements').focus();
  say('详细范例已放入要求框。请按自己的需要修改；刚才的工作选项保持不变。');
}

function numberPoints() {
  Array.from(byId('review-points').children).forEach((li, index) => {
    li.querySelector('textarea').setAttribute('aria-label', `第 ${index + 1} 条要做的事`);
    li.querySelector('button').setAttribute('aria-label', `删除第 ${index + 1} 条`);
  });
}

function addPoint(text = '') {
  const li = element('li');
  const row = element('div', undefined, 'point-row');
  const input = element('textarea'); input.rows = 3; input.value = text;
  const remove = element('button', '删除'); remove.type = 'button';
  input.addEventListener('input', invalidate);
  remove.addEventListener('click', () => {
    const next = li.nextElementSibling || li.previousElementSibling;
    li.remove(); numberPoints(); invalidate();
    (next?.querySelector('textarea') || byId('add-point')).focus();
    say('这一条已删除。请核对其余条目。');
  });
  row.append(input, remove); li.append(row); byId('review-points').append(li);
  numberPoints();
  return input;
}

function prepareReview() {
  const text = byId('requirements').value;
  const exactExample = data.examples.find(item => item.detailed === text);
  const example = exactExample || find('examples', exampleId);
  const signature = JSON.stringify([objectId, sourceId, resultId, similarId, text, example.id]);
  // Keep read-back edits when revisiting the same input. Changed input invalidates it.
  if (signature === reviewSignature) return;
  invalidate();
  reviewSignature = signature;
  customReview = !exactExample;
  const readback = example.readback;
  byId('simulation-note').textContent = customReview
    ? `你输入了自己的文字，或改写了范例。这个静态原型不能理解自由文本；下面借用「${example.title}」的预制复述，属于模拟，不代表对你原文的理解。请对照原文自行改写。`
    : `下面是「${example.title}」事先写好的复述，标为演示示例；并非现场理解或生成。请逐条核对。`;
  byId('review-selection').textContent = choiceSummary();
  byId('original-text').textContent = text;
  byId('review-object').value = `你选择的处理对象：${find('objects', objectId).title}。\n范例中的范围：${readback.scope}`;
  byId('review-points').replaceChildren();
  readback.points.forEach(point => addPoint(point));
  byId('review-basis').value = readback.basis;
  byId('review-result').value = `你选择的形式：${find('results', resultId).title}。\n范例中的要求：${readback.result}`;
  const reminders = [...readback.reminders];
  if (sourceId === 'undecided') reminders.unshift('资料来源尚未决定。');
  if (objectId !== example.object) reminders.unshift('所选处理对象与这个范例不同；这些检查要点未针对你所选的工作方式整理。');
  if (customReview) reminders.unshift('自写原文尚未被理解，下面的内容需要你自己对照修改。');
  byId('review-reminders').value = reminders.map(item => `· ${item}`).join('\n');
}

async function start() {
  data = JSON.parse(byId('offline-data').textContent);
  // file:// cannot fetch adjacent JSON reliably. Its checked-in snapshot works offline.
  if (location.protocol === 'http:' || location.protocol === 'https:') {
    try {
      const response = await fetch('./examples.json'); // Static local asset, not an API.
      if (!response.ok) throw new Error('Local data unavailable');
      data = await response.json();
    } catch {
      say('外部范例文件未能读取，已使用本页附带的演示副本。');
    }
  }
  choices('objects', data.objects, 'object', objectId, selectObject);
  byId('sources').textContent = '选好处理对象后，这里会显示来源选项。';
  byId('results').textContent = '选好处理对象后，这里会显示结果形式。';
  data.skills.forEach(skill => {
    const button = element('button'); button.type = 'button';
    button.append(element('strong', skill.title), element('small', `${skill.description} ${skill.example}`));
    button.addEventListener('click', () => {
      selectObject(skill.object);
      similarId = skill.id;
      document.querySelector(`[name="object"][value="${objectId}"]`).checked = true;
      exampleId = skill.exampleId; byId('example-select').value = exampleId; renderExample();
      byId('similar-note').textContent = `已从「${skill.title}」演示项开始。专业要求未复制，下一步由你写。`;
      say('已选择相似工作的演示项。原来填写的文字已保留。');
    });
    byId('similar-skills').append(button);
  });
  data.examples.forEach(example => {
    const option = element('option', example.title); option.value = example.id;
    byId('example-select').append(option);
  });
  renderExample();
  byId('example-select').addEventListener('change', event => {
    exampleId = event.target.value; renderExample();
    say('范例已切换。你的要求框没有改变。');
  });
  byId('use-example').addEventListener('click', () => {
    if (byId('requirements').value && byId('requirements').value !== find('examples', exampleId).detailed) {
      byId('replace-question').hidden = false; byId('replace-example').focus();
    } else applyExample();
  });
  byId('replace-example').addEventListener('click', applyExample);
  byId('keep-text').addEventListener('click', () => {
    byId('replace-question').hidden = true; byId('requirements').focus(); say('已保留你的文字。');
  });
  byId('requirements').addEventListener('input', () => {
    invalidate(); byId('replace-question').hidden = true;
    if (byId('requirements').value.trim()) {
      byId('writing-error').hidden = true; byId('requirements').removeAttribute('aria-invalid');
    }
  });
  document.querySelectorAll('[data-step]').forEach(button => button.addEventListener('click', () => showStep(Number(button.dataset.step))));
  [['to-writing',2],['back-to-choice',1],['to-review',3],['back-to-writing',2]].forEach(([id,step]) => byId(id).addEventListener('click', () => showStep(step)));
  ['review-object','review-basis','review-result','review-reminders'].forEach(id => byId(id).addEventListener('input', invalidate));
  byId('add-point').addEventListener('click', () => { invalidate(); addPoint().focus(); });
  byId('confirm-review').addEventListener('click', () => {
    isConfirmed = true;
    byId('confirmed-text').textContent = customReview
      ? '你已确认本页手工编辑后的演示内容。原型未理解自写原文，不能据此判断需求已被准确整理。'
      : '你已确认本页演示复述。此确认仅用于体验流程。';
    byId('confirmed').hidden = false;
    byId('confirm-review').textContent = '已确认（演示）'; byId('confirm-review').disabled = true;
    say('本次演示已确认。没有生成或保存 skill。');
  });
}
start().catch(() => {
  say('演示数据无法读取。请把 index.html、styles.css、app.js 和 examples.json 放在同一文件夹后重新打开。');
});
