// 成片状态 + 刷新 + 渲染 + 导航 + 选择
// ===== 成片预览状态 =====
var _deliverablesState = {
    projectName: null,
    mode: 'auto',
    subpath: '',
    files: [],
    folders: [],
    breadcrumbs: [],
    selected: {},
    selectedFolders: {},
    running: false,
    _polls: {}   // 活跃的进度轮询句柄（modal 关闭时统一清理，防止后台持续请求）
};

// 登记一个进度轮询句柄；modal 关闭时会自动清理。
// 句柄可以是：setInterval 的 id（数字）或一个取消函数（串行递归轮询用）。
function _trackDelivPoll(key, handle){
    _deliverablesState._polls = _deliverablesState._polls || {};
    _deliverablesState._polls[key] = handle;
    return handle;
}
function _cancelDelivPoll(handle){
    if(handle == null) return;
    if(typeof handle === 'function'){ try{ handle(); }catch(_){} }
    else { try{ clearInterval(handle); }catch(_){} }
}
function _clearDelivPoll(key){
    var p = _deliverablesState && _deliverablesState._polls && _deliverablesState._polls[key];
    if(p != null){ _cancelDelivPoll(p); delete _deliverablesState._polls[key]; }
}
// 关闭成片详情 modal，并清理所有活跃轮询（防止后台每 2s 持续请求 /api/projects）
function closeDeliverablesModal(){
    _deliverablesState.request = null;
    _deliverablesState.session = null;
    var polls = _deliverablesState && _deliverablesState._polls;
    if(polls){
        Object.keys(polls).forEach(function(k){
            _cancelDelivPoll(polls[k]);
        });
        polls = {};
        _deliverablesState._polls = polls;
    }
    _deliverablesState.running = false;
    var modal = document.getElementById('detailModal');
    if(modal){ modal.classList.remove('active'); }
}

function openDeliverablesModal(projectName, forceMode, autoReview=false){
    closeDeliverablesModal();
    _deliverablesState.session = {};
    _deliverablesState.files = [];
    _deliverablesState.folders = [];
    _deliverablesState.breadcrumbs = [];
    _deliverablesState.deliveryCheck = null;
    _deliverablesState.projectName = projectName;
    _deliverablesState.mode = forceMode || 'auto';
    _deliverablesState.subpath = '';
    _deliverablesState.selected = {};
    _deliverablesState.selectedFolders = {};
    var modal = document.getElementById('detailModal');
    if(modal){ modal.classList.add('active'); }
    return refreshDeliverablesList(autoReview);
}

async function refreshDeliverablesList(autoReview=false){
    const request = _deliverablesState.request = {};
    var name = _deliverablesState.projectName;
    var content = document.getElementById('detailContent');
    if(content){
        content.innerHTML = '<div style="padding:40px;text-align:center;color:#86868b">⏳ 扫描成片目录...</div>';
    }
    try{
        var mode = _deliverablesState.mode;
        if(mode === 'auto'){
            try{
                var pinfo = await api('GET', '/api/project/' + encodeURIComponent(name));
                var proj = pinfo.project || pinfo;
                var st = proj.custom_status || '';
                mode = (st === '修改中') ? 'revising' : 'editing';
            }catch(_){ mode = 'editing'; }
        }
        if(_deliverablesState.request!==request)return;
        _deliverablesState.mode = mode;

        var url = '/api/output_files/' + encodeURIComponent(name) + '?mode=' + encodeURIComponent(mode);
        if(_deliverablesState.subpath) url += '&subpath=' + encodeURIComponent(_deliverablesState.subpath);

        var resp = await api('GET', url);
        if(_deliverablesState.request!==request)return;

        if(!resp || resp.ok===false)throw new Error(resp?.message || '未能读取成片目录');
        _deliverablesState.nextRevision = resp?.next_revision_folder || '';
        if(Array.isArray(resp)){
            _deliverablesState.files = resp;
            _deliverablesState.folders = [];
            _deliverablesState.breadcrumbs = [];
        } else {
            _deliverablesState.files = resp.files || [];
            _deliverablesState.folders = resp.folders || [];
            _deliverablesState.breadcrumbs = resp.breadcrumbs || [];
            _deliverablesState.deliveryCheck = resp.delivery_check || null;
        }
        renderDeliverablesModal();

        // 自动全选 + 批量回传（审核流程：二部项目待提交审核/修改回传）
        if(autoReview===true && _deliverablesState.files.length){
          _deliverablesState.selected = Object.fromEntries(_deliverablesState.files.map(f=>[f.name,true]));
          renderDeliverablesModal();
          deliverBatch();
        }else if(autoReview===true && mode==='revising'){
          toast('请选择本次修改目录，核对文件后再批量回传','info');
        }
        return _deliverablesState.session;
    }catch(e){
        if(_deliverablesState.request!==request)return;
        console.error("[deliverables]", e);
        var c2 = document.getElementById('detailContent');
        if(c2) c2.innerHTML = '<div style="padding:40px;text-align:center;color:#ff3b30">❌ 加载失败: ' + WB.escHtml(e.message) + '</div>';
    }
}

// 目录或模式切换后，同名文件对应的源和目标都会变化。
function changeDeliverLocation(mode,subpath){
  const state=_deliverablesState;
  if(state.mode!==mode || state.subpath!==subpath){
    state.selected={};
    state.selectedFolders={};
    state.files=[];
    state.folders=[];
    state.deliveryCheck=null;
  }
  state.mode=mode;
  state.subpath=subpath;
  return refreshDeliverablesList();
}

function navDelivFolder(subpath){
  const state=_deliverablesState;
  return changeDeliverLocation(state.mode,state.subpath ? state.subpath+'/'+subpath : subpath);
}
function navDelivTo(subpath){
  return changeDeliverLocation(_deliverablesState.mode,subpath||'');
}
function switchDelivMode(projectName,newMode){
  if(projectName===_deliverablesState.projectName)return changeDeliverLocation(newMode,'');
}

function _fmtSize(bytes){
  if(bytes < 1024) return bytes + ' B';
  if(bytes < 1024*1024) return (bytes/1024).toFixed(1) + ' KB';
  if(bytes < 1024*1024*1024) return (bytes/1024/1024).toFixed(1) + ' MB';
  return (bytes/1024/1024/1024).toFixed(2) + ' GB';
}

function _extractEpNum(filename){
  var m;
  // 1.mp4 / 01.mp4
  m = filename.match(/^(\d+)/);
  if(m) return parseInt(m[1], 10);
  // 第1集 / 第01集
  m = filename.match(/第\s*(\d+)\s*集/);
  if(m) return parseInt(m[1], 10);
  // EP01 / ep1 / Ep01
  m = filename.match(/[Ee][Pp][\s_-]*(\d+)/);
  if(m) return parseInt(m[1], 10);
  // S01E01 取 E 后面
  m = filename.match(/[Ee](\d+)/);
  if(m) return parseInt(m[1], 10);
  return null;
}

function renderDeliverablesModal(){
  var content = $('detailContent');
  var name = _deliverablesState.projectName;
  var files = _deliverablesState.files || [];
  var folders = _deliverablesState.folders || [];

  if(files.length === 0 && folders.length === 0){
    var curMode = _deliverablesState.mode || 'editing';
    var isRevising = curMode === 'revising';
    var title = isRevising ? '📝 修改文件夹' : '🎬 成片输出详情';
    var emptyText = isRevising
      ? (_deliverablesState.subpath ? '当前修改文件夹里还没有文件' : '还没有修改文件夹，可以直接新建当天的第一轮修改')
      : '📭 组内NAS 01上映单集版 目录中暂时没有找到视频文件';
    var switchBtn = isRevising
      ? '<button class="btn btn-sm" style="background:#0071e3;color:#fff" onclick="switchDelivMode(\'' + jsq(name) + '\', \'editing\')">🎬 看成片</button>'
      : '<button class="btn btn-sm" style="background:#0071e3;color:#fff" onclick="switchDelivMode(\'' + jsq(name) + '\', \'revising\')">✏️ 看修改</button>';
    var openSrcBtn = isRevising
      ? '<button class="btn btn-sm" onclick="openSmart(\'' + jsq(name) + '\', \'revising\')">📁 打开修改目录</button>'
      : '<button class="btn btn-sm" onclick="openSmart(\'' + jsq(name) + '\', \'group_output\')">📁 打开成片目录</button>';
    content.innerHTML =
      '<div style="padding:24px">'
        + '<div style="font-size:15px;font-weight:600;margin-bottom:16px">' + title + '</div>'
        + '<div style="padding:40px;text-align:center;color:#86868b;border:2px dashed #e5e5ea;border-radius:12px">'
          + emptyText
          + '<div style="margin-top:12px;display:flex;flex-wrap:wrap;gap:8px;justify-content:center">'
            + todayRevisionButton()
            + (isRevising && _deliverablesState.subpath ? '<button class="btn btn-sm" onclick="navDelivTo(&quot;&quot;)">返回修改列表</button>' : '')
            + switchBtn
            + openSrcBtn
            + '<button class="btn btn-sm" onclick="editDelivOutputDir()">📁 修改成片目录</button>'
            + '<button class="btn btn-sm" onclick="openSmart(\'' + htm(name) + '\', \'delivery\')">📦 打开交付目录</button>'
            + '<button class="btn btn-sm" onclick="closeDeliverablesModal()">关闭</button>'
          + '</div>'
        + '</div>'
      + '</div>';
    return;
  }

  // 回传状态统计
  var deliveredCount = files.filter(function(f){ return f.delivered; }).length;
  var mismatchCount = files.filter(function(f){ return f.delivery_status === 'size_mismatch'; }).length;
  var pendingCount = files.length - deliveredCount;

  // 过滤
  var filt = _deliverablesState.delivFilter || 'all';
  var filteredFiles = files;
  if(filt === 'pending') filteredFiles = files.filter(function(f){ return !f.delivered || f.delivery_status === 'size_mismatch'; });
  else if(filt === 'delivered') filteredFiles = files.filter(function(f){ return f.delivered && f.delivery_status !== 'size_mismatch'; });

  // 统计
  var totalBytes = files.reduce(function(s, f){ return s + (f.size||0); }, 0);
  var vids = files.filter(function(f){ var e = (f.ext||'').toLowerCase(); return ['.mp4','.mov','.mkv','.avi','.webm'].indexOf(e) >= 0; });
  var epNums = files.map(function(f){ return _extractEpNum(f.name); }).filter(function(n){ return n !== null; });
  var epMin = epNums.length ? Math.min.apply(null, epNums) : '-';
  var epMax = epNums.length ? Math.max.apply(null, epNums) : '-';

  // 全选 checkbox 状态（基于过滤后的文件）
  var allSelected = filteredFiles.length > 0 && filteredFiles.every(function(f){ return _deliverablesState.selected[f.name]; });

  // 文件行（基于过滤后的文件, 但 idx 用原 idx 保证 previewDelivFile 和 deliverOne 正常）
  var rows = filteredFiles.map(function(f, idx){
    var realIdx = files.indexOf(f);
    var ep = _extractEpNum(f.name);
    var epHtml = (ep !== null)
      ? '<span class="deliv-ep-badge">第' + String(ep).padStart(2,'0') + '集</span>'
      : '<span style="color:#c5221f;font-size:11px">未识别</span>';
    // 该集剪辑师（来自后端 list_output_files 附带的 editor 字段）
    var editor = (f.editor || '').trim();
    var editorHtml = editor
      ? '<span class="deliv-editor-badge" title="该集剪辑师">👤 ' + htm(editor) + '</span>'
      : '<span style="color:#c0c0c5;font-size:11px">—</span>';
    var checked = _deliverablesState.selected[f.name] ? 'checked' : '';
    var rowId = 'deliv-row-' + realIdx;
    var ext = (f.ext||'').toLowerCase();
    var isVideo = ['.mp4','.mov','.mkv','.avi','.webm'].indexOf(ext) >= 0;
    var icon = isVideo ? '🎥' : '📄';
    var btnClass = isVideo ? 'btn-primary' : '';

    // 回传状态 badge
    var status = f.delivery_status || (f.delivered ? 'delivered' : 'pending');
    var statusBadge = '';
    var rowBg = '';
    if(status === 'delivered'){
      statusBadge = '<span style="display:inline-flex;align-items:center;gap:2px;padding:1px 8px;border-radius:10px;background:#d4edda;color:#155724;font-size:11px">✅ 已回传</span>';
      rowBg = 'background:#f9fafb';
    } else if(status === 'size_mismatch'){
      statusBadge = '<span style="display:inline-flex;align-items:center;gap:2px;padding:1px 8px;border-radius:10px;background:#fff3cd;color:#856404;font-size:11px">⚠️ 大小不符</span>';
      rowBg = 'background:#fff9e6';
    } else {
      statusBadge = '<span style="display:inline-flex;align-items:center;gap:2px;padding:1px 8px;border-radius:10px;background:#f8d7da;color:#721c24;font-size:11px">❌ 未回传</span>';
      rowBg = 'background:#fff5f5';
    }

    return '<tr id="' + rowId + '" style="' + rowBg + '">'
      + '<td class="deliv-td-ck"><input type="checkbox" ' + checked + ' data-deliv-ck="' + htm(f.name) + '" onchange="toggleDelivRow(\'' + jsq(f.name) + '\')"></td>'
      + '<td class="deliv-td-ep">' + epHtml + '</td>'
      + '<td class="deliv-td-editor">' + editorHtml + '</td>'
      + '<td class="deliv-td-name" title="' + htm(f.path) + '" data-thumb="' + (isVideo ? htm(f.path) : '') + '">' + icon + ' ' + htm(f.name) + '</td>'
      + '<td class="deliv-td-size">' + _fmtSize(f.size||0) + '</td>'
      + '<td style="font-size:12px">' + statusBadge + '</td>'
      + '<td class="deliv-td-time">' + htm(f.mtime||'') + '</td>'
      + '<td class="deliv-td-actions">'
        + '<button class="btn btn-sm ' + btnClass + '" onclick="previewDelivFile(\'' + jsq(name) + '\', \'' + jsq(f.name) + '\')">▶ 预览</button> '
        + '<button class="btn btn-sm" onclick="deliverOne(\'' + jsq(name) + '\', \'' + jsq(f.name) + '\', ' + realIdx + ')">⚡ 回传</button>'
      + '</td>'
    + '</tr>';
  }).join('');

  // 选中计数
  var selCount = Object.values(_deliverablesState.selected).filter(Boolean).length;

  content.innerHTML =
    '<div class="deliv-modal-wrap">'
      // Header
      + '<div class="deliv-header">'
        + '<div class="deliv-title">🎬 成片输出详情</div>'
        + '<span style="flex:1"></span>'
        + '<button class="btn btn-sm" onclick="delivUploadCurrentDir()" '
        +   'style="margin-right:14px;padding:4px 12px;font-size:12px;background:#0071e3;color:#fff;border-radius:6px" '
        +   'title="打开分秒帧窗口并复制成片目录路径">📤 上传到分秒帧</button>'
        + '<span class="deliv-close" onclick="closeDeliverablesModal()">×</span>'
      + '</div>'

            // Breadcrumbs (revising 模式)
      + ((_deliverablesState.mode === 'revising' || _deliverablesState.mode === 'delivery') && _deliverablesState.breadcrumbs.length > 0 ? (function(){
          // 在面包屑最前面加一个显眼的"返回根目录"按钮
          var crumbHtml = '<button onclick="navDelivTo()" style="margin-right:8px;padding:2px 8px;background:#fff;border:1px solid #e5e5ea;border-radius:4px;cursor:pointer;font-size:11px">⬅ 返回根目录</button>';
          var crumbs = _deliverablesState.breadcrumbs.map(function(b, idx){
            var clickable = idx < _deliverablesState.breadcrumbs.length - 1;
            var sp = _deliverablesState.breadcrumbs.slice(0, idx+1).map(function(x){ return x.path; }).filter(Boolean).join('/');
            var safeSp = jsq(sp);
            return (clickable
              ? '<a href="javascript:void(0)" onclick="navDelivTo(\'' + safeSp + '\')" style="color:#0071e3;text-decoration:none">' + htm(b.name) + '</a>'
              : '<span style="color:#1d1d1f;font-weight:600">' + htm(b.name) + '</span>');
          }).join(' <span style="color:#86868b">/</span> ');
          return '<div style="padding:10px 16px;background:#f5f5f7;border-bottom:1px solid #e5e5ea;font-size:12px;display:flex;align-items:center">' + crumbHtml + crumbs + '</div>';
        })() : '')

// 修改模式提示 banner
      + (_deliverablesState.mode === 'revising'
        ? '<div style="padding:8px 16px;background:#fff3cd;color:#856404;border-bottom:1px solid #ffeaa7;font-size:12px">📝 当前是 <b>修改中</b> 状态，正在查看修改文件夹里的视频</div>'
        : (_deliverablesState.mode === 'delivery'
           ? (function(){
                var dc = _deliverablesState.deliveryCheck;
                if(!dc || !dc.base_exists){
                  return '<div style="padding:8px 16px;background:#d4edda;color:#155724;border-bottom:1px solid #c3e6cb;font-size:12px">📦 当前查看 <b>000交付</b> 文件夹 — 尚未创建交付目录，进入后可查看子文件夹</div>';
                }
                var scopeLabel=dc.scope_limit?'前 '+Number(dc.scope_limit)+' 集 · ':'';
                if(dc.all_ok){
                  var okCount = dc.folders.length;
                  var safeName = jsq(name);
                  return '<div style="padding:10px 16px;background:#d4edda;color:#155724;border-bottom:1px solid #c3e6cb;font-size:13px;font-weight:600">✅ ' + scopeLabel + '交付文件已完成（' + okCount + ' 个文件夹全部齐套）— 请进行下一步质检</div>'
                    + '<div style="padding:8px 16px;background:#f0f8f0;border-bottom:1px solid #c3e6cb;font-size:12px">'
                    + dc.folders.map(function(f){
                        return '<span style="display:inline-block;margin-right:12px;margin-bottom:4px">✅ ' + htm(f.name) + ' (' + f.actual + '/' + f.expected + ')</span>';
                      }).join('')
                    + '</div>'
                    + '<div style="padding:14px 16px;background:#e8f5e9;border-bottom:1px solid #c3e6cb;display:flex;gap:10px;align-items:center">'
                    + '<button onclick="delivGoQA(\'' + safeName + '\')" style="padding:9px 24px;font-size:14px;font-weight:600;background:#2E7D32;color:#fff;border:none;border-radius:6px;cursor:pointer;box-shadow:0 2px 6px rgba(46,125,50,0.3)">🔍 立即质检</button>'
                    + '<button onclick="delivMarkQA(\'' + safeName + '\')" style="padding:9px 16px;font-size:13px;background:#fff;border:1px solid #2E7D32;color:#2E7D32;border-radius:6px;cursor:pointer">⚙️ 标记「待质检」</button>'
                    + '<button onclick="closeDeliverablesModal()" style="margin-left:auto;padding:9px 16px;font-size:12px;background:transparent;border:none;color:#6b6b70;cursor:pointer">关闭预览</button>'
                    + '</div>';
                }
                // 不齐套 — 显示详细缺失情况
                var bad = dc.folders.filter(function(f){ return !f.ok; });
                var good = dc.folders.filter(function(f){ return f.ok; });
                var header = '<div style="padding:10px 16px;background:#fff3cd;color:#856404;border-bottom:1px solid #ffeaa7;font-size:13px;font-weight:600">⚠️ ' + scopeLabel + '交付文件待核对（共 ' + dc.folders.length + ' 个文件夹，' + bad.length + ' 个异常）</div>';
                var gridHtml = '<div style="padding:8px 16px;background:#fffdf0;border-bottom:1px solid #ffeaa7;font-size:12px">';
                dc.folders.forEach(function(f){
                  var color = f.ok ? '#2E7D32' : '#c5221f';
                  var emoji = f.ok ? '✅' : '❌';
                  var label = f.actual + '/' + f.expected;
                  if(f.expected>f.actual)label += ' 缺 ' + (f.expected-f.actual);
                  if(f.duplicate_episodes?.length)label += ' 重复集号 ' + f.duplicate_episodes.map(Number).join('、');
                  gridHtml += '<div style="display:flex;align-items:center;gap:6px;padding:3px 0">'
                    + '<span>' + emoji + '</span>'
                    + '<span style="color:#1d1d1f;font-weight:600">' + htm(f.name) + '</span>'
                    + '<span style="color:' + color + ';font-weight:600;margin-left:auto">' + label + '</span>'
                    + '</div>';
                  // 缺失集数：显示具体缺哪一集 + 剪辑师
                  if(!f.ok && f.missing_episodes && f.missing_episodes.length){
                    var epsHtml = f.missing_episodes.map(function(me){
                      var ed = (me.editor || '').trim();
                      return '<span style="display:inline-block;background:#ffe8e8;color:#c5221f;border:1px solid #f5c6c6;border-radius:4px;padding:1px 6px;margin:2px 4px 2px 0;font-size:11px">第' + me.episode + '集' + (ed ? ' · 👤' + htm(ed) : '') + '</span>';
                    }).join('');
                    gridHtml += '<div style="padding:0 0 6px 24px;color:#666">缺：' + (epsHtml || '（无法识别集号）') + '</div>';
                  }
                });
                gridHtml += '</div>';
                return header + gridHtml;
              })()
           : ''))

        // Folders 列表 (revising 模式根目录，带 checkbox 勾选整文件夹回传)
      + (_deliverablesState.folders.length > 0 ? (function(){
          var _m = _deliverablesState.mode;
          var selFolders = _deliverablesState.selectedFolders || {};
          var _sp = _deliverablesState.subpath || ''; var _spDeep = _sp.includes('\\') || _sp.includes('/'); var folderSelectable = ((_m === 'revising' && !_sp) || ((_m === 'delivery' || _m === 'editing') && !_spDeep));
          var allFoldersSel = folderSelectable && _deliverablesState.folders.length > 0 && _deliverablesState.folders.every(function(f){ return selFolders[f.name]; });
          var folderRows = _deliverablesState.folders.map(function(f){
            var checked = selFolders[f.name] ? 'checked' : '';
            var cbHtml = folderSelectable
              ? '<input type="checkbox" ' + checked + ' onclick="event.stopPropagation();toggleDelivFolderSel(\'' + jsq(f.name) + '\')" style="width:16px;height:16px">'
              : '';
            var selBg = selFolders[f.name] ? 'background:#e8f4fd;' : '';
            return '<div style="display:flex;align-items:center;gap:12px;padding:12px 16px;border-bottom:1px solid #f0f0f0;cursor:pointer;' + selBg + '" onclick="navDelivFolder(\'' + jsq(f.path) + '\')">'
              + cbHtml
              + '<span style="font-size:24px">📁</span>'
              + '<div style="flex:1;min-width:0">'
                + '<div style="font-weight:600;font-size:14px">' + htm(f.name) + '</div>'
                + '<div style="font-size:11px;color:#86868b">' + (folderSelectable ? (_m === 'delivery' ? '点击进入 · 勾选回传到制作部' : '点击进入 · 勾选整文件夹回传') : '点击进入查看') + '</div>'
              + '</div>'
              + '<span style="display:flex;align-items:center;gap:6px;flex-shrink:0" onclick="event.stopPropagation()">'
                + '<button class="btn btn-sm" title="在资源管理器中打开" onclick="event.stopPropagation();delivFolderAction(\'reveal\',\'' + jsq(f.abs_path || f.path) + '\',\'' + jsq(f.name) + '\')" style="padding:2px 7px;font-size:11px">📂 打开</button>'
                + '<button class="btn btn-sm" title="复制文件夹路径" onclick="event.stopPropagation();delivFolderAction(\'copy\',\'' + jsq(f.abs_path || f.path) + '\',\'' + jsq(f.name) + '\')" style="padding:2px 7px;font-size:11px">📋 复制路径</button>'
                + '<span style="color:#86868b">▶</span>'
              + '</span>'
            + '</div>';
          }).join('');
          var selFolderCount = Object.values(selFolders).filter(Boolean).length;
          var headerHtml = folderSelectable
            ? '<div style="display:flex;align-items:center;flex-wrap:wrap;gap:8px;padding:8px 16px;background:#fafafa;border-bottom:1px solid #e5e5ea;font-size:12px">'
                + '<input type="checkbox" ' + (allFoldersSel?'checked':'') + ' onchange="toggleAllDelivFolders(this.checked)" style="width:14px;height:14px">'
                + '<b>' + (_m === 'delivery' ? '全选交付文件夹' : '全选修改文件夹') + '</b>'
                + '<span style="color:#86868b">已选文件夹 ' + selFolderCount + ' / ' + _deliverablesState.folders.length + '</span>'
                + '<span style="flex:1"></span>'
                + '<button class="btn btn-sm" onclick="delivNewFolder()" style="padding:2px 10px;font-size:11px" title="在当前位置新建文件夹（默认当天日期+修改）">📁 新建文件夹</button>'
                + todayRevisionButton()
                + '<button class="btn btn-sm" onclick="delivUploadToFenmiaozhen()" style="padding:2px 10px;font-size:11px;background:#0071e3;color:#fff"' + (selFolderCount===0?' disabled':'') + ' title="打开分秒帧窗口并把选中文件夹路径复制到剪贴板，可直接拖拽或 Ctrl+V 上传">📤 上传到分秒帧</button>'
                + '<button class="btn btn-sm btn-primary" onclick="deliverFolders()" style="padding:2px 10px;font-size:11px"' + (selFolderCount===0?' disabled':'') + '>⚡ ' + (_m === 'delivery' ? '回传到制作部' : '回传选中文件夹') + '</button>'
              + '</div>'
            : '';
          return '<div style="border:1px solid #e5e5ea;border-radius:8px;margin:12px 16px;overflow:hidden">' + headerHtml + folderRows + '</div>';
        })() : '')

// delivery 根目录 — 隐藏文件表格相关
      + ((_deliverablesState.mode === 'delivery' && (_deliverablesState.subpath || '').replace('\\','/').split('/').length <= 1) ? '' : (
        // Stats banner
      '<div class="deliv-stats">'
        + '<div class="deliv-stat-item"><b>' + files.length + '</b> 个文件</div>'
        + '<div class="deliv-stat-item"><b>' + _fmtSize(totalBytes) + '</b> 总大小</div>'
        + '<div class="deliv-stat-item"><b>' + vids.length + '</b> 个视频</div>'
        + '<div class="deliv-stat-item">集号范围 <b>' + epMin + ' ~ ' + epMax + '</b></div>'
        + '<div style="flex:1;min-width:12px"></div>'
        // 回传进度
        + '<div style="display:flex;align-items:center;gap:8px">'
          + '<span style="font-size:12px;color:#6b6b70">回传进度</span>'
          + '<div style="width:140px;height:8px;background:#e5e5ea;border-radius:4px;overflow:hidden">'
            + '<div style="width:' + (files.length ? Math.round(deliveredCount*100/files.length) : 0) + '%;height:100%;background:linear-gradient(90deg,#2E7D32,#27ae60);border-radius:4px;transition:width .3s"></div>'
          + '</div>'
          + '<span style="font-size:12px;font-weight:600;color:' + (deliveredCount===files.length?'#2E7D32':'#86868b') + '">' + deliveredCount + '/' + files.length + '</span>'
          + (mismatchCount ? '<span style="font-size:11px;color:#b58100;background:#fff3cd;padding:1px 6px;border-radius:8px">⚠️'+mismatchCount+'</span>' : '')
        + '</div>'
      + '</div>'

      // Toolbar
      + '<div class="deliv-toolbar">'
        + '<label class="deliv-all-label"><input type="checkbox" ' + (allSelected?'checked':'') + ' onchange="toggleAllDeliv(this.checked)"> 全选</label>'
        + '<span style="margin-left:8px;color:#6b6b70;font-size:12px">已选 <b style="color:#0071e3">' + selCount + '</b> / ' + filteredFiles.length + '</span>'
        // 过滤按钮组
        + '<div style="margin-left:16px;display:flex;border:1px solid #e5e5ea;border-radius:6px;overflow:hidden">'
          + '<button class="btn btn-sm" style="border:none;border-radius:0;padding:4px 10px;font-size:11px;' + (filt==='all'?'background:#0071e3;color:#fff':'background:#fff;color:#6b6b70') + '" onclick="setDelivFilter(\'all\')">全部 ' + files.length + '</button>'
          + '<button class="btn btn-sm" style="border:none;border-radius:0;padding:4px 10px;font-size:11px;' + (filt==='pending'?'background:#c5221f;color:#fff':'background:#fff;color:#6b6b70') + '" onclick="setDelivFilter(\'pending\')">未回传 ' + (files.length-deliveredCount) + '</button>'
          + '<button class="btn btn-sm" style="border:none;border-radius:0;padding:4px 10px;font-size:11px;' + (filt==='delivered'?'background:#2E7D32;color:#fff':'background:#fff;color:#6b6b70') + '" onclick="setDelivFilter(\'delivered\')">已回传 ' + deliveredCount + '</button>'
        + '</div>'
        + '<div style="flex:1"></div>'
        + '<button class="btn btn-sm btn-primary" onclick="openBothDirs()" style="background:#2E7D32">📂 源→交付 (拖文件)</button>'
        + (_deliverablesState.mode === 'revising'
          ? '<button class="btn btn-sm" onclick="openSmart(\'' + jsq(name) + '\', \'revising\')">📁 修改目录</button>'
          : '<button class="btn btn-sm" onclick="openSmart(\'' + jsq(name) + '\', \'group_output\')">📁 成片目录</button>')
        + '<button class="btn btn-sm" id="deliv-output-dir-btn" onclick="editDelivOutputDir()" title="个别项目成片不在默认 01上映单集版 目录时，可单独指定存放目录名">📁 修改成片目录</button>'
        + '<button class="btn btn-sm" onclick="openSmart(\'' + jsq(name) + '\', \'delivery\')">📦 交付目录</button>'
        + '<button class="btn btn-sm" onclick="refreshDeliverablesList()">🔄 刷新</button>'
        + '<button class="btn btn-sm btn-primary" onclick="deliverBatch()" ' + (selCount===0||_deliverablesState.running?'disabled':'') + '>⚡ 批量回传 (' + selCount + ')</button>'
      + '</div>'

      // Table
      + '<div class="deliv-table-wrap">'
        + '<table class="deliv-table">'
          + '<thead><tr>'
            + '<th style="width:36px"></th>'
            + '<th style="width:80px">集号</th>'
            + '<th style="width:90px">剪辑师</th>'
            + '<th>文件名</th>'
            + '<th style="width:90px">大小</th>'
            + '<th style="width:110px">状态</th>'
            + '<th style="width:130px">修改时间</th>'
            + '<th style="width:170px">操作</th>'
          + '</tr></thead>'
          + '<tbody>' + rows + '</tbody>'
        + '</table>'
      + '</div>'
      )
    )
    + '</div>';
}

// ===== 上传到分秒帧：打开分秒帧窗口 + 把选中文件夹路径复制到剪贴板 =====
// 分秒帧的上传是在它自己网页里发起的（腾讯云 COS 分片），后端拿不到文件句柄，
// 所以无法真正代它上传。这里做的是“最接近一键”的方案：
//   1) 自动打开该项目对应的分秒帧窗口
//   2) 把选中文件夹的绝对路径写入剪贴板
//   3) 用户直接拖文件夹进窗口，或在分秒帧上传框里 Ctrl+V 定位
async function uploadRevisionFolder(name, folder){
  const r = await api('POST','/api/project/' + encodeURIComponent(name) + '/fm-review',
    {action:'preview_upload', folder});
  toast(r.message, r.ok ? 'success' : 'warning');
}

async function delivUploadCurrentDir(){
  var name = _deliverablesState.projectName || '';
  if(!name){ toast('未选中项目', 'warning'); return; }
  try{

    if(_deliverablesState.mode === 'revising'){
      const folder = (_deliverablesState.subpath || '').split(/[\\/]/)[0];
      if(folder) return await uploadRevisionFolder(name, folder);
      return await delivUploadToFenmiaozhen();
    }
    var d = await api('GET', '/api/fenmiaozhen/link/' + encodeURIComponent(name));
    var url = (d && d.ok && d.has_link) ? d.url : '';
    if(!url){
      var entered = prompt('🔗 请输入「' + name + '」在分秒帧的上传项目页地址：', 'https://app.mediatrack.cn/');
      if(!entered) return;
      entered = entered.trim();
      if(entered.indexOf('mediatrack.cn') < 0){ toast('只允许分秒帧（mediatrack.cn）网址', 'error'); return; }
      var saved = await api('POST', '/api/fenmiaozhen/link/' + encodeURIComponent(name), { url: entered });
      if(!(saved && saved.ok)){ toast((saved && saved.msg) || '分秒帧链接保存失败', 'error'); return; }
      url = saved.url || entered;
    }
    // 后端按项目名自己解析成片目录并复制到剪贴板，前端不传任意路径
    var r = await api('POST', '/api/_self/fenmiaozhen', {
      url: url,
      title: '分秒帧 - ' + name,
      project: name, open_folder: true
    });
    if(r && r.ok){
      toast(r.path_copied
        ? '已打开分秒帧和成片目录，路径已复制'
        : '✅ 已打开分秒帧窗口（未找到成片目录，路径未复制）', 'success', 5000);
    } else {
      window.open(url, '_blank');
      toast((r && r.message) || '已在浏览器打开分秒帧', 'info');
    }
  }catch(e){
    toast('上传到分秒帧失败: ' + (e.message || e), 'error');
  }
}

async function delivUploadToFenmiaozhen(){
  var name = _deliverablesState.projectName || '';
  var sel = _deliverablesState.selectedFolders || {};
  var names = Object.keys(sel).filter(function(k){ return sel[k]; });
  if(!names.length){ toast('请先勾选要上传的文件夹', 'warning'); return; }
  var folders = _deliverablesState.folders || [];
  var picked = folders.filter(function(f){ return names.indexOf(f.name) >= 0; });
  if(!picked.length){ toast('找不到选中的文件夹', 'error'); return; }
  var abs = picked[0].abs_path || picked[0].path || '';
  if(!abs){ toast('无法获取文件夹路径', 'error'); return; }

  try{
    if(_deliverablesState.mode === 'revising'){
      if(picked.length > 1 && !confirm('将打开第一个选中的修改目录「' + picked[0].name + '」，是否继续？'))return;
      return await uploadRevisionFolder(name, picked[0].name);
    }
    // 1) 拿分秒帧链接（没有就让用户填一次，之后记住）
    var d = await api('GET', '/api/fenmiaozhen/link/' + encodeURIComponent(name));
    var url = (d && d.ok && d.has_link) ? d.url : '';
    if(!url){
      var entered = prompt('🔗 请输入「' + name + '」在分秒帧的上传项目页地址：', 'https://app.mediatrack.cn/');
      if(!entered) return;
      entered = entered.trim();
      if(entered.indexOf('mediatrack.cn') < 0){ toast('只允许分秒帧（mediatrack.cn）网址', 'error'); return; }
      var saved = await api('POST', '/api/fenmiaozhen/link/' + encodeURIComponent(name), { url: entered });
      if(!(saved && saved.ok)){ toast((saved && saved.msg) || '分秒帧链接保存失败', 'error'); return; }
      url = saved.url || entered;
    }

    // 2) 打开窗口 + 打开资源管理器 + 复制「部门前缀-项目名」到剪贴板
    var r = await api('POST', '/api/_self/fm_open?project=' + encodeURIComponent(name));
    if(r && r.ok){
      // 同时弹出资源管理器并定位到该文件夹，方便直接拖进去上传
      try{
        api('POST', '/api/project/' + encodeURIComponent(name) + '/preview_folder', {
          mode: _deliverablesState.mode,
          subpath: _deliverablesState.subpath || '',
          folder: abs,
          action: 'reveal'
        }).catch(function(){});
      }catch(_){}
      var extra = names.length > 1
        ? '（共选 ' + names.length + ' 个，已复制第一个「' + picked[0].name + '」）'
        : '';
      toast('✅ 已打开分秒帧窗口，文件夹路径已复制' + extra + '。把文件夹拖进去，或在上传处 Ctrl+V', 'success');
    } else {
      toast((r && r.message) || '打开分秒帧窗口失败', 'error');
    }
  }catch(e){
    toast('上传到分秒帧失败: ' + (e.message || e), 'error');
  }
}

function toggleDelivRow(filename){
  _deliverablesState.selected[filename] = !_deliverablesState.selected[filename];
  renderDeliverablesModal();
}

function setDelivFilter(filter){
  _deliverablesState.delivFilter = filter;
  renderDeliverablesModal();
}

function toggleAllDeliv(checked){
  var filt = _deliverablesState.delivFilter || 'all';
  var base = _deliverablesState.files || [];
  if(filt === 'pending') base = base.filter(function(f){ return !f.delivered || f.delivery_status === 'size_mismatch'; });
  else if(filt === 'delivered') base = base.filter(function(f){ return f.delivered && f.delivery_status !== 'size_mismatch'; });
  _deliverablesState.selected = {};
  if(checked){
    base.forEach(function(f){ _deliverablesState.selected[f.name] = true; });
  }
  renderDeliverablesModal();
}

function toggleDelivFolderSel(folderName){
  _deliverablesState.selectedFolders = _deliverablesState.selectedFolders || {};
  _deliverablesState.selectedFolders[folderName] = !_deliverablesState.selectedFolders[folderName];
  renderDeliverablesModal();
}

function toggleAllDelivFolders(checked){
  _deliverablesState.selectedFolders = {};
  if(checked){
    (_deliverablesState.folders||[]).forEach(function(f){ _deliverablesState.selectedFolders[f.name] = true; });
  }
  renderDeliverablesModal();
}


async function delivGoQA(name){
  closeDeliverablesModal();
  if(typeof qaStartFor === 'function'){
    await qaStartFor(name);
  } else if(typeof switchTab === 'function'){
    switchTab('qa');
    toast('已切换到质检 Tab，请手动选择项目', 'info');
  }
}

async function delivMarkQA(name){
  try{
    await api('POST', '/api/project/' + encodeURIComponent(name) + '/custom_status', {
      custom_status: '待质检'
    });
    toast('✅ 状态已更新为「待质检」', 'success');
    renderDashboard();
    refreshDeliverablesList();
  }catch(e){
    toast('❌ 更新失败: ' + e.message, 'error');
  }
}

// ===== 预览界面文件夹操作：在资源管理器打开 / 复制路径 =====
async function delivFolderAction(action, folderPath, folderName){
  var name = _deliverablesState.projectName;
  var mode = _deliverablesState.mode;
  var subpath = _deliverablesState.subpath || '';
  if(!name){ toast('缺少项目', 'warning'); return; }
  try{
    var r = await api('POST', '/api/project/' + encodeURIComponent(name) + '/preview_folder', {
      mode: mode, subpath: subpath, folder: folderPath, action: action
    });
    if(!r || !r.ok){
      toast(r && r.message || '操作失败', 'error');
      return;
    }
    if(action === 'reveal'){
      toast('📂 已在资源管理器中打开', 'success');
    } else if(action === 'copy'){
      if(navigator.clipboard && navigator.clipboard.writeText){
        navigator.clipboard.writeText(r.path).then(function(){
          toast('📋 已复制路径: ' + r.path, 'success');
        }).catch(function(){ _delivCopyFallback(r.path); });
      } else {
        _delivCopyFallback(r.path);
      }
    }
  }catch(e){
    toast('❌ 操作失败: ' + e.message, 'error');
  }
}

function _delivCopyFallback(text){
  try{
    var ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    document.execCommand('copy');
    document.body.removeChild(ta);
    toast('📋 已复制路径: ' + text, 'success');
  }catch(e){
    toast('❌ 复制失败: ' + e.message, 'error');
  }
}

// ===== 预览界面：新建文件夹（默认填入当天日期+修改） =====
function _todayRevFolderName(){
  var d = new Date();
  var mm = String(d.getMonth()+1).padStart(2,'0');
  var dd = String(d.getDate()).padStart(2,'0');
  return mm + dd + '修改';
}
async function delivNewFolder(){
  var name = _deliverablesState.projectName;
  var mode = _deliverablesState.mode;
  var subpath = _deliverablesState.subpath || '';
  if(!name){ toast('缺少项目', 'warning'); return; }
  // 默认填入"当天日期+修改"（如 0825修改），可直接确定或修改
  var newName = window.prompt('请输入新文件夹名称（默认当天日期+修改）：', _todayRevFolderName());
  if(!newName || !newName.trim()) return;
  try{
    var r = await api('POST', '/api/project/' + encodeURIComponent(name) + '/preview_folder', {
      mode: mode, subpath: subpath, folder: '', action: 'mkdir', name: newName.trim()
    });
    if(!r || !r.ok){
      toast(r && r.message || '创建失败', 'error');
      return;
    }
    toast('✅ 已创建文件夹: ' + r.path, 'success');
    refreshDeliverablesList();
  }catch(e){
    toast('❌ 创建失败: ' + e.message, 'error');
  }
}

const creatingRevision = new Set();

function todayRevisionButton(){
  const state = _deliverablesState;
  if(state.mode !== 'revising' || state.subpath) return '';
  const busy = creatingRevision.has(state.projectName);
  const label = '＋ 新建' + (state.nextRevision ? ' ' + state.nextRevision : '当日修改文件夹');
  return '<button type="button" class="btn btn-sm wb-new-revision" onclick="delivNewTodayRevFolder()"'
    + ' title="按当天最高轮次继续新建，保留之前的修改文件夹"'
    + (busy ? ' disabled aria-busy="true"' : '') + '>' + (busy ? '正在创建…' : htm(label)) + '</button>';
}

async function delivNewTodayRevFolder(){
  const state = _deliverablesState, name = state.projectName;
  if(!name || state.mode !== 'revising' || state.subpath || creatingRevision.has(name)) return;
  const atRoot = () => state.projectName === name && state.mode === 'revising' && !state.subpath && state.session;
  creatingRevision.add(name);
  const button = document.querySelector('#detailContent .wb-new-revision');
  if(button){
    button.disabled = true;
    button.setAttribute('aria-busy','true');
    button.textContent = '正在创建…';
  }
  let created = false;
  try{
    const r = await api('POST', '/api/project/' + encodeURIComponent(name) + '/preview_folder', {
      mode: 'revising', action: 'mkdir_revision'
    });
    if(!r?.ok || !r.name) throw new Error(r?.message || '未能确认新目录，请刷新查看');
    created = true;
    toast('已创建 ' + r.name, 'success');
  }catch(e){
    toast(e.message || '修改文件夹创建失败', 'error');
  }finally{
    creatingRevision.delete(name);
    if(atRoot()){
      if(created) await refreshDeliverablesList();
      else {
        const current = document.querySelector('#detailContent .wb-new-revision');
        if(current) current.outerHTML = todayRevisionButton();
      }
    }
  }
}

// ===== 修改成片存放目录 =====
// 个别项目的成片不在默认的 01上映单集版 目录，可在这里单独指定存放目录名。
async function editDelivOutputDir(){
  var name = _deliverablesState.projectName;
  if(!name){ toast('缺少项目', 'warning'); return; }
  var btn = document.querySelector('#deliv-output-dir-btn');
  if(btn){ btn.disabled = true; btn.textContent = '⏳ 读取中...'; }
  try{
    var d = await api('GET', '/api/project/' + encodeURIComponent(name) + '/output_dir');
    if(!d || !d.ok){ toast((d && d.message) || '读取失败', 'error'); return; }
    var cur = d.effective_dir_name || '';
    var stored = d.dir_name || '';
    var tip = stored
      ? '该项目当前单独指定成片目录为：' + stored + '\n\n'
      : '';
    var entered = window.prompt(
      '修改该项目「' + name + '」的成片存放目录名\n\n'
      + '说明：个别项目的成片不在默认「01上映单集版」目录，\n'
      + '可在这里单独指定成片所在的子目录名（如：02上映多集版）。\n\n'
      + '当前实际生效目录：' + cur + '\n'
      + tip
      + '输入新的目录名（留空 = 恢复默认「01上映单集版」）：',
      stored || cur || '01上映单集版'
    );
    if(entered === null) return; // 取消
    var newName = (entered || '').trim();
    if(!newName){ newName = ''; } // 空串 = 恢复默认
    var r = await api('POST', '/api/project/' + encodeURIComponent(name) + '/output_dir', { dir_name: newName });
    if(r && r.ok){
      toast('✅ ' + (r.message || '成片目录已更新'), 'success');
    } else {
      toast((r && r.message) || '更新失败', 'error');
      return;
    }
    // 清空已缓存的文件列表，强制重新按新目录名扫描
    _deliverablesState.files = [];
    _deliverablesState.folders = [];
    _deliverablesState.subpath = '';
    _deliverablesState.breadcrumbs = [];
    refreshDeliverablesList();
  }catch(e){
    toast('❌ 操作失败: ' + e.message, 'error');
  }finally{
    if(btn){ btn.disabled = false; btn.textContent = '📁 修改成片目录'; }
  }
}
