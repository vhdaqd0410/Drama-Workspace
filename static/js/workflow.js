// 生产状态沿用数据库原值。看板、快捷筛选、顺序和下一步共用同一套阶段。
(function (WB) {
  'use strict';
  const esc = WB.escHtml;
  const stages = [
    ['分集中','分集'], ['剪辑中','剪辑'], ['待提交审核','待送审'],
    ['审核中','审核'], ['修改中','修改'], ['待交付','交付准备'],
    ['@qa','质检'], ['交付中','待回传']
  ];
  const order = new Map(stages.map(([key], i) => [key, i]));
  order.set('已完成', stages.length);
  const erbu = p => String(p.source_department || p.department || '').includes('二部');
  const rework = p => p.custom_status === '修改中' && (p.qa_rework === true || /^质检未通过[，,]/.test(p.sync_progress || ''));
  const needSync = p => !!p.production_path && p.custom_status !== '已完成' && !p.is_completed &&
    (p.on_group === false || (p.sync_status === 'pending' && /失败|中断/.test(p.sync_progress || '')));

  function stage(p) {
    const status = p.custom_status || '';
    if (rework(p) || status === '质检中' || status === '待质检') return '@qa';
    if (/^[二三四五六七八九十]审中$/.test(status)) return '审核中';
    if (status === '已交付') return '交付中';
    return status;
  }
  function label(p) {
    if (rework(p)) return '质检待修复';
    if (p.custom_status === '交付中') return '待回传';
    if (p.custom_status === '待提交审核') return '待送审';
    if (p.custom_status === '待交付') return '待交付';
    return p.custom_status || (needSync(p) ? '待同步' : '未设置');
  }
  function matches(p, key) {
    if (key === '@fix') return rework(p);
    if (key === '待同步') return needSync(p);
    if (key === '修改中' || key === '交付中') return stage(p) === key;
    if (key === '审核中' || key === '@qa') return stage(p) === key;
    return !key || key === p.custom_status;
  }
  // 单阶段筛选随着用户主动推进的项目切换，保留月份、部门和综合筛选。
  function follow(selected, project, nextStatus) {
    if (!selected || !project || !matches(project, selected) ||
        ['@all','@active','@left','@month'].includes(selected)) return selected;
    const updated = {custom_status:nextStatus};
    return matches(updated, selected) ? selected : stage(updated);
  }
  function rank(p) {
    const index = order.get(stage(p));
    return index == null ? 99 : index + (p.custom_status === '质检中' ? .2 : rework(p) ? .4 : 0);
  }

  function next(p, output) {
    const name = esc(p.name), status = p.custom_status || '';
    const act = (id, text, primary = true) =>
      `<button type="button" class="flow-action${primary ? ' is-primary' : ''}" data-flow-click="${id}" data-project="${name}">${text}</button>`;
    const line = (tip, actions, tone = '') =>
      `<div class="flow-next ${tone}"><span>${esc(tip)}</span>${actions}</div>`;
    if (p.sync_status === 'syncing') return '';
    if (needSync(p)) return line('组内素材尚未同步完整',act('sync', '同步素材'));
    if (rework(p)) return line('质检未通过',act('report','查看报告',false)+act('qa','重新质检'),'is-fix');
    switch (stage(p)) {
      case '分集中':
        return line('确认集号和负责人',act('assign','继续分集')+act('savePlan','同步分集',false));
      case '剪辑中':
        if (output?.ok && output.output_found === false) return line('未找到成片目录',act('previewInitial','核对目录',false));
        if (output?.ok && output.pending_count) return line('正在输出，完成后再核对',act('previewInitial','查看初版',false));
        if (output?.ok && output.missing?.length) {
          if (output.unnamed?.length) return line('有文件未识别集号',act('previewInitial','核对文件'));
          return line('等待交回初版',act('copyInitial','复制缺集',false));
        }
        if (!(output?.ok && output.total > 0 && output.current_count >= output.total &&
            !output.pending_count && !output.missing?.length)) {
          return line('成片齐备后送审',act('initial',erbu(p) ? '回传初版' : '初版送审',false));
        }
        return erbu(p) ? line('初版已齐，待送审',act('initial','回传初版')) :
          line('初版已齐，待送审',act('uploadInitial','上传初版') + act('review','已上传，送审',false));
      case '待提交审核':
        return erbu(p) ? line('回传到制作部审核',act('initial','回传初版')) :
          line('上传后粘贴审阅链接',act('uploadInitial','上传初版') + act('review','已上传，送审',false));
      case '审核中': {
        const n = WB.fmReview?.number(p.name);
        const tip = (n ? '第 ' + n + ' 轮 · ' : '') + '等制作部反馈';
        return line(tip,act('revise','转修改',false)+act('pass','审核通过',false),'is-review');
      }
      case '修改中':
        if (erbu(p)) return line('修改交回制作部',act('resubmit','回传修改') + act('pass','审核通过',false));
        if (WB.fmReview?.has(p.name)) return WB.fmReview.card(p);
        return line('核对修改成片',act('resubmit','提交复审') + act('pass','审核通过',false));
      case '待交付':
        return line('按模板备齐交付文件',act('delivery','交付预览',false)+act('waitQa','转待质检'));
      case '@qa':
        return status === '质检中' ? line('质检任务',act('progress','查看进度')) :
          line('检查版本和集号',act('qa','开始质检'));
      case '交付中':
        return line(/^质检通过/.test(p.sync_progress || '') ? '质检通过，核对回传文件' : '核对回传文件',
          act('report','质检报告',false)+act('delivery','回传预览'),'is-transfer');
      case '已完成': return '';
      default: return !status && p.group_path ? line('项目已在组内',act('assign','开始分集')) : '';
    }
  }

  function queue(projects, selected) {
    const el = document.getElementById('flowQueue');
    if (!el) return;
    const counts = new Map();
    for (const p of projects) {
      const key = stage(p);
      if (order.has(key)) counts.set(key, (counts.get(key)||0) + 1);
    }
    const prev = el.querySelector(':focus')?.dataset.stage;
    el.innerHTML = stages.map(([key,title], i) => {
      const count = counts.get(key) || 0;
      const active = selected === key;
      return (i ? '<span aria-hidden="true">' + (key === '修改中' ? '⇄' : '›') + '</span>' : '') +
        `<button type="button" data-stage="${key}" aria-pressed="${active}" ${!count && !active ? 'disabled' : ''}
          title="${active ? '取消阶段筛选' : '只看' + title + '项目'}">${title}<b>${count}</b></button>`;
    }).join('');
    if (prev) el.querySelector('[data-stage="' + CSS.escape(prev) + '"]')?.focus({preventScroll:true});
  }

  async function run(id, name) {
    switch(id) {
      case 'sync': return syncMaterial(name);
      case 'assign': return openFenjiFor(name);
      case 'savePlan': return goFenjiSync(name);
      case 'copyInitial': return copyInitialMissing(name);
      case 'previewInitial': return openDeliverablesModal(name,'editing');
      case 'initial': return submitReview(name);
      case 'uploadInitial': return openInitialUpload(name);
      case 'review': return updateStatus(name,'审核中');
      case 'revise': return updateStatus(name,'修改中');
      case 'resubmit': return submitRevision(name);
      case 'pass': return finalReviewComplete(name);
      case 'waitQa': return updateStatus(name,'待质检');
      case 'delivery': return openDeliverablesModal(name,'delivery');
      case 'qa': return qaStartFor(name);
      case 'report': return openQaReportFor(name);
      case 'progress': return switchTab('qa');
    }
  }

  document.addEventListener('click', async e => {
    document.querySelectorAll('.flow-more[open]').forEach(menu=>{
      if (!menu.contains(e.target) || e.target.closest('button')) menu.open = false;
    });
    const target = e.target.closest?.('button[data-flow-click],#flowQueue [data-stage],#showMonthCharts');
    if (!target || target.disabled) return;
    if (target.id === 'showMonthCharts') {
      const panel = document.getElementById('overviewCharts');
      panel.hidden = !panel.hidden;
      target.setAttribute('aria-expanded', String(!panel.hidden));
      if (!panel.hidden) renderOverviewCharts();
      return;
    }
    if (target.dataset.stage) {
      const select = document.getElementById('filterStatus');
      select.value = select.value === target.dataset.stage ? '' : target.dataset.stage;
      renderDashboard(true);
      return;
    }
    const project = target.dataset.project;
    target.disabled = true;
    target.setAttribute('aria-busy','true');
    try { await run(target.dataset.flowClick, project); }
    catch (error) { toast(error.message || '操作未完成','error'); }
    finally { target.disabled = false; target.removeAttribute('aria-busy'); }
  });

  document.addEventListener('keydown', event => {
    if(event.key === 'Escape')document.querySelectorAll('.flow-more[open]').forEach(el => {el.open=false;});
  });
  WB.flow = {stage, label, matches, follow, rank, next, queue, rework, erbu};
})(window.WB);
