"""TypeScript 迁移门禁：typecheck、双向产物新鲜度、导出面基线、模块痕迹。

Phase 1 只迁 core.js（src/editor/core.ts → editor/core.js）。本测试自动被
run_all.py 的 test_*.py 发现，不需要改 run_all.py。

设计见 docs/TS-MIGRATION.md §3.6：
  1. 用本地 node_modules/typescript 跑 typecheck；没装直接失败并提示 npm ci，
     不静默跳过（否则唯一的类型/新鲜度门禁会变成假绿）。
  2. 编译到系统临时目录，与 editor/ 下的产物做字节比较（含反向新鲜度：
     产物清单里每项必须有对应 TS 源，临时输出里也不能有清单外的 JS）。
  3. 在 vm 里加载产物，核对 core 的 42 个顶层函数与 8 个顶层 const 基线，
     没有额外全局或 tsc helper。
  4. 产物 node --check（根 package.json 的 commonjs 上下文能抓出误加的 export），
     确认没有 import/export/CommonJS 痕迹，并验证 js/package.json 的
     type: module 仍让画布扩展通过 node --check。

    .venv/Scripts/python.exe -I custom_nodes/ComfyUI-caption-dataset/tests/test_editor_ts.py
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))       # tests/
PKG = os.path.dirname(HERE)                              # 包根
SRC_DIR = os.path.join(PKG, "src", "editor")
EDITOR_DIR = os.path.join(PKG, "editor")
TSC_JS = os.path.join(PKG, "node_modules", "typescript", "bin", "tsc")

# 生成产物清单：每次迁移新文件时同步增加（名字 = src/editor/<name>.ts → editor/<name>.js）
GENERATED = ["core.js", "app-editor.js", "app-env.js", "drag-reorder.js", "splitter.js"]


# Phase 1 core.js 导出面基线（原 core.js 的 42 个顶层函数 + 8 个顶层 const）
CORE_FUNCTIONS = sorted([
    "captionBadge", "checkBaiduCredentials", "dedupe", "duplicateKeepPlan",
    "duplicateOrderedItems", "favoriteKey", "favoriteLooksEnglish", "findMatches",
    "firstSynonym", "fmtBytes", "hasTranslation", "joinSentences", "joinTags",
    "looksChinese", "looksLikeTags", "moveInArray", "moveTag", "normalizeEngine",
    "normalizeRecaptionBackend", "normalizeReviewFilter", "normalizeSimilarityMode",
    "normalizeSimilaritySort", "normalizeSimilarityThreshold", "reorderSentences",
    "replaceAllMatches", "replaceAtRange", "reviewMatches", "settingsDirtyFields",
    "settingsDiscardMessage", "shortAgo", "shortPath", "similarityFilterAndSort",
    "similarityPercent", "similarityScoreOf", "similarityStatusText",
    "splitSentencesClientWithSeps", "splitTags", "tagLookupKeys",
    "translateReadiness", "wordHasHit", "wordOffsets", "wordStem",
])
CORE_CONSTS = {
    "BAIDU_MIN_LEN": 8,
    "SIMILARITY_PRESETS": {"similar": 0.75, "duplicate": 0.92},
    "SIMILARITY_MODES": ["off", "similar", "duplicates"],
    "SIMILARITY_SORTS": ["similarity", "stem"],
    "SIMILARITY_MIN": 0.5,
    "SIMILARITY_MAX": 0.99,
    "TRANSLATE_ENGINES": ["baidu", "local", "api"],
    "RECAPTION_BACKENDS": ["local", "api"],
}

# Phase 2a app-editor.js 导出面基线（原 app-editor.js 的 46 个顶层函数 + 12 个顶层 const/let）
APP_EDITOR_FUNCTIONS = sorted([
    "afterReplace", "applyWordRange", "bindWordPicking", "buildWordSpans",
    "clearWordSelection", "currentHits", "expandEnglish", "fillReplaceInput",
    "findCaseSensitive", "findNext", "findQueryText", "focusFindMatch",
    "forgetTranslations", "invalidateTagSearchCache", "loadFallbackSuggestions",
    "loadInputHelp", "loadReplaceHelp", "loadTagSuggestions", "lookupTag",
    "openFindDialog", "openReplaceDialog", "refreshFind", "refreshFindButtonState",
    "removeSelectionBar", "renderEditor", "renderEmptyCaption", "renderFindPreview",
    "renderRawMode", "renderSuggest", "replaceAll", "replaceOne",
    "resolveTagGlossAndCache", "save", "searchTags", "setupMagnifier",
    "showInputChips", "showSelectionBar", "splitSentencesClient",
    "syncRawModeButton", "toggleRawMode", "translate", "translateMany",
    "translateOne", "translateRange", "translateTagGlosses", "wireSentenceDrag",
])
APP_EDITOR_LEXICALS = [
    "MAG_ZOOMS", "magCleanup", "magApi", "selectionBar", "WORD_SPLIT",
    "wordPick", "pendingReplace", "replaceToken", "searchEpoch",
    "tagSearchCache", "inputHelpTimer", "findState",
]

# Phase 2 热身 app-env.js 导出面基线（6 个顶层函数 + 3 个顶层 const/let）
APP_ENV_FUNCTIONS = sorted([
    "refreshEnvCheck", "renderEnvError", "renderEnvItem",
    "renderEnvReport", "revealEnvPath", "wireEnvPanel",
    "applyPresetPaths", "copyTextFromInput", "openModelSetupTab",
    "refreshModelSetupStatus", "renderModelSetupStatus", "renderSetupPresetCard",
    "fmtSetupBytes", "startPresetDownload", "wireModelSetupPanel",
])
APP_ENV_LEXICALS = {
    "ENV_STATUS_LABEL": "object",
    "ENV_STATUS_MARK": "object",
    "envChecking": "boolean",
    "setupTimer": "object",
    "setupLastData": "object",
}

# Phase 2 热身 drag-reorder.js 导出面基线（1 个顶层函数 + 3 个顶层 const）
DRAG_REORDER_FUNCTIONS = ["enableDragReorder"]
DRAG_REORDER_CONSTS = {"DRAG_THRESHOLD": 5, "DRAG_EDGE": 28, "DRAG_SCROLL_STEP": 14}

# Phase 2 热身 splitter.js 导出面基线（原 splitter.js 的 13 个顶层函数 + 3 个顶层 const）
SPLITTER_FUNCTIONS = sorted([
    "paneLayoutWide", "clampPaneWidth", "loadPaneWidths", "savePaneWidths",
    "paneColumnWidths", "setPaneAria", "applyPaneWidths", "setPanePx",
    "resetPaneWidths", "intendedPaneWidths", "startPaneDrag", "nudgePane",
    "initPaneSplitters",
])
SPLITTER_CONSTS = {
    "PANE_FIXED_WIDTH": 40,
    "PANE_WIDTHS_KEY": "captionEditor.paneWidths",
    "PANE_MIN_WIDTH": {"left": 150, "image": 220, "editor": 340},
}
failures = []


def check(name, cond, detail=""):
    if cond:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}  {detail}")
        failures.append(name)


def run_node(args, cwd=PKG):
    return subprocess.run(["node"] + args, cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def tail(text, n=20):
    return "\n".join((text or "").strip().splitlines()[-n:])


print("=" * 68)

if not os.path.isfile(TSC_JS):
    print(f"  未安装本地 typescript（找不到 {TSC_JS}）。")
    print("  请在包根执行 `npm ci` 后重跑；本测试不静默跳过。")
    print("=" * 68)
    print("失败 1 项")
    sys.exit(1)

# 1. typecheck（只检查 TS 源，不产出）
tc = run_node([TSC_JS, "-p", "tsconfig.json", "--noEmit"])
if tc.returncode != 0 and "panic: bundled" in (tc.stderr or "") + (tc.stdout or ""):
    print("  本地 tsc 无法启动：原生编译器 panic（bundled lib 找不到）。")
    print("  若项目位于 Windows 的 Low 完整性标签目录（如 custom_nodes），")
    print("  从该目录启动的 exe 会被降为低完整性、读不到同目录文件；")
    print("  把 node_modules 装到普通目录再用 junction 链回项目即可。")
    print(tail(tc.stderr or tc.stdout))
    print("=" * 68)
    print("失败 1 项")
    sys.exit(1)
check("tsc --noEmit 通过（TS 源无类型错误）",
      tc.returncode == 0, tail(tc.stdout + "\n" + tc.stderr))

# 2. 编译到临时目录，与 editor/ 下产物逐字节比较（正向 + 反向新鲜度）
tmpdir = tempfile.mkdtemp(prefix="cd_ts_")
try:
    em = run_node([TSC_JS, "-p", "tsconfig.json", "--outDir", tmpdir])
    check("tsc 编译到临时目录成功", em.returncode == 0,
          tail(em.stdout + "\n" + em.stderr))

    emitted = []
    for root, _dirs, files in os.walk(tmpdir):
        for f in files:
            if f.endswith(".js"):
                emitted.append(os.path.relpath(os.path.join(root, f), tmpdir)
                               .replace("\\", "/"))
    emitted.sort()
    check("临时输出非空", len(emitted) > 0, str(emitted))

    # 正向：临时产物必须与 editor/ 下已提交产物逐字节一致
    for rel in emitted:
        fresh_path = os.path.join(tmpdir, rel)
        built_path = os.path.join(EDITOR_DIR, rel)
        if not os.path.isfile(built_path):
            check(f"{rel} 产物存在", False, "editor/ 下缺少该产物，请运行 npm run build")
            continue
        fresh = open(fresh_path, "rb").read()
        built = open(built_path, "rb").read()
        check(f"{rel} 与 TS 源编译结果一致",
              fresh == built,
              "产物过期或源/产物漂移；请运行 npm run build 更新产物")

    # 反向：清单里每个产物都必须有对应 TS 源；临时输出里不能有清单外的 JS
    for name in GENERATED:
        src = os.path.join(SRC_DIR, name[:-3] + ".ts")
        check(f"{name} 有对应 TS 源", os.path.isfile(src),
              f"缺少 src/editor/{name[:-3]}.ts；删源后遗留的产物应一并删除")
    extra = [rel for rel in emitted if rel not in GENERATED]
    check("临时输出没有清单外的 JS", not extra,
          f"出现了未登记产物 {extra}；请同步更新 test_editor_ts.py 的 GENERATED 清单")
finally:
    shutil.rmtree(tmpdir, ignore_errors=True)

# 3. 导出面基线：在 vm 里真加载产物，核对函数/常量集合且无额外全局
probe = (
    "const vm=require('vm'),fs=require('fs');"
    "const sb={};vm.createContext(sb);"
    "const base=new Set(Object.keys(sb));"
    "vm.runInContext(fs.readFileSync(process.env.CD_CORE_JS,'utf8'),sb);"
    "const keys=Object.keys(sb).filter(k=>!base.has(k));"
    "const fns=keys.filter(k=>typeof sb[k]==='function').sort();"
    "const extras=keys.filter(k=>typeof sb[k]!=='function');"
    "const names=JSON.parse(process.env.CD_CONST_NAMES);"
    "const consts={};"
    "for(const n of names){consts[n]=JSON.parse(vm.runInContext('JSON.stringify('+n+')',sb));}"
    "console.log(JSON.stringify({fns,extras,consts}));"
)
env = dict(os.environ)
env["CD_CORE_JS"] = os.path.join(EDITOR_DIR, "core.js")
env["CD_CONST_NAMES"] = json.dumps(list(CORE_CONSTS.keys()))
pr = subprocess.run(["node", "-e", probe], cwd=PKG, capture_output=True, text=True,
                    encoding="utf-8", errors="replace", env=env)
probe_ok = pr.returncode == 0
surface = {}
if probe_ok:
    try:
        surface = json.loads((pr.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        probe_ok = False
check("vm 加载产物并提取导出面", probe_ok, tail(pr.stdout + "\n" + pr.stderr))
if probe_ok:
    check("core 顶层函数名集合等于 Phase 1 基线（42 个）",
          surface.get("fns") == CORE_FUNCTIONS,
          f"多出 {sorted(set(surface.get('fns') or []) - set(CORE_FUNCTIONS))} "
          f"缺少 {sorted(set(CORE_FUNCTIONS) - set(surface.get('fns') or []))}")
    check("core 没有额外非函数全局（无 tsc helper）",
          surface.get("extras") == [], str(surface.get("extras")))
    consts = surface.get("consts") or {}
    bad_consts = {k: consts.get(k) for k, v in CORE_CONSTS.items() if consts.get(k) != v}
    check("core 的 8 个顶层 const 值不变（含跨文件 BAIDU_MIN_LEN/SIMILARITY_PRESETS）",
          not bad_consts, str(bad_consts))

# 3b. app-editor.js 导出面：在 core 之后的沙箱里加载，核对 46 函数 + 12 个顶层词法绑定
probe_app = (
    "const vm=require('vm'),fs=require('fs');"
    "const sb={console,"
    "document:{getElementById:()=>({}),querySelectorAll:()=>[],querySelector:()=>null,"
    "addEventListener(){},createElement:()=>({classList:{add(){},remove(){}},style:{},"
    "append(){},addEventListener(){}}),createDocumentFragment:()=>({}),"
    "createTextNode:()=>({}),body:{append(){}}},"
    "window:{matchMedia:()=>({matches:false}),addEventListener(){},"
    "innerWidth:1000,innerHeight:800},bootstrap:{},state:{},"
    "setTimeout:()=>0,clearTimeout(){}};"
    "vm.createContext(sb);"
    "const base=new Set(Object.keys(sb));"
    "vm.runInContext(fs.readFileSync(process.env.CD_CORE_JS,'utf8'),sb);"
    "const coreKeys=new Set(Object.keys(sb));"
    "vm.runInContext(fs.readFileSync(process.env.CD_APP_JS,'utf8'),sb);"
    "const fns=Object.keys(sb).filter(k=>!coreKeys.has(k)&&typeof sb[k]==='function').sort();"
    "const names=JSON.parse(process.env.CD_LEX_NAMES);"
    "const lex={};"
    "for(const n of names){"
    "try{lex[n]=vm.runInContext('typeof '+n,sb);}catch(e){lex[n]='ERR:'+e.message;}}"
    "console.log(JSON.stringify({fns,lex}));"
)
env2 = dict(os.environ)
env2["CD_CORE_JS"] = os.path.join(EDITOR_DIR, "core.js")
env2["CD_APP_JS"] = os.path.join(EDITOR_DIR, "app-editor.js")
env2["CD_LEX_NAMES"] = json.dumps(APP_EDITOR_LEXICALS)
pr2 = subprocess.run(["node", "-e", probe_app], cwd=PKG, capture_output=True, text=True,
                     encoding="utf-8", errors="replace", env=env2)
surface2 = {}
app_ok = pr2.returncode == 0
if app_ok:
    try:
        surface2 = json.loads((pr2.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        app_ok = False
check("vm 加载 app-editor 产物并提取导出面", app_ok, tail(pr2.stdout + "\n" + pr2.stderr))
if app_ok:
    check("app-editor 顶层函数名集合等于 Phase 2a 基线（46 个）",
          surface2.get("fns") == APP_EDITOR_FUNCTIONS,
          f"多出 {sorted(set(surface2.get('fns') or []) - set(APP_EDITOR_FUNCTIONS))} "
          f"缺少 {sorted(set(APP_EDITOR_FUNCTIONS) - set(surface2.get('fns') or []))}")
    lex = surface2.get("lex") or {}
    bad_lex = {k: lex.get(k) for k in APP_EDITOR_LEXICALS
               if lex.get(k) not in ("object", "number")}
    check("app-editor 的 12 个顶层词法绑定（selectionBar/pendingReplace/findState 等）仍可解析",
          not bad_lex, str(bad_lex))

# 3c. app-env.js 导出面：独立沙箱加载，核对 6 函数 + 3 词法绑定且无额外全局
probe_env = (
    "const vm=require('vm'),fs=require('fs');"
    "const sb={console,"
    "document:{getElementById:()=>null,createElement:()=>({classList:{add(){},remove(){}},"
    "style:{},dataset:{},append(){},addEventListener(){}})},"
    "window:{},toast(){},api:async()=>({})};"
    "vm.createContext(sb);"
    "const base=new Set(Object.keys(sb));"
    "vm.runInContext(fs.readFileSync(process.env.CD_ENV_JS,'utf8'),sb);"
    "const keys=Object.keys(sb).filter(k=>!base.has(k));"
    "const fns=keys.filter(k=>typeof sb[k]==='function').sort();"
    "const extras=keys.filter(k=>typeof sb[k]!=='function');"
    "const names=JSON.parse(process.env.CD_ENV_LEX);"
    "const lex={};"
    "for(const n of Object.keys(names)){"
    "try{lex[n]={type:vm.runInContext('typeof '+n,sb),"
    "value:vm.runInContext('JSON.stringify('+n+')',sb)};}"
    "catch(e){lex[n]={type:'ERR:'+e.message};}}"
    "console.log(JSON.stringify({fns,extras,lex}));"
)
env3 = dict(os.environ)
env3["CD_ENV_JS"] = os.path.join(EDITOR_DIR, "app-env.js")
env3["CD_ENV_LEX"] = json.dumps(APP_ENV_LEXICALS)
pr3 = subprocess.run(["node", "-e", probe_env], cwd=PKG, capture_output=True, text=True,
                     encoding="utf-8", errors="replace", env=env3)
surface3 = {}
env_ok = pr3.returncode == 0
if env_ok:
    try:
        surface3 = json.loads((pr3.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        env_ok = False
check("vm 加载 app-env 产物并提取导出面", env_ok, tail(pr3.stdout + "\n" + pr3.stderr))
if env_ok:
    check("app-env 顶层函数名集合等于基线（6 个）",
          surface3.get("fns") == APP_ENV_FUNCTIONS,
          f"多出 {sorted(set(surface3.get('fns') or []) - set(APP_ENV_FUNCTIONS))} "
          f"缺少 {sorted(set(APP_ENV_FUNCTIONS) - set(surface3.get('fns') or []))}")
    check("app-env 没有额外非函数全局", surface3.get("extras") == [],
          str(surface3.get("extras")))
    lex3 = surface3.get("lex") or {}
    bad_lex3 = {k: lex3.get(k) for k, t in APP_ENV_LEXICALS.items()
                if (lex3.get(k) or {}).get("type") != t}
    check("app-env 的 3 个顶层词法绑定类型不变", not bad_lex3, str(bad_lex3))
    check("app-env 的 envChecking 初始值为 false",
          (lex3.get("envChecking") or {}).get("value") == "false",
          str(lex3.get("envChecking")))

# 3d. drag-reorder.js 导出面：带 window/document 桩的沙箱，核对 1 函数 + 3 常量且无额外全局
probe_drag = (
    "const vm=require('vm'),fs=require('fs');"
    "const sb={console,window:{addEventListener(){},removeEventListener(){}},"
    "document:{body:{}},setTimeout:()=>0};"
    "vm.createContext(sb);"
    "const base=new Set(Object.keys(sb));"
    "vm.runInContext(fs.readFileSync(process.env.CD_DRAG_JS,'utf8'),sb);"
    "const keys=Object.keys(sb).filter(k=>!base.has(k));"
    "const fns=keys.filter(k=>typeof sb[k]==='function').sort();"
    "const extras=keys.filter(k=>typeof sb[k]!=='function');"
    "const names=JSON.parse(process.env.CD_DRAG_CONST_NAMES);"
    "const consts={},ctypes={};"
    "for(const n of names){"
    "consts[n]=JSON.parse(vm.runInContext('JSON.stringify('+n+')',sb));"
    "ctypes[n]=vm.runInContext('typeof '+n,sb);}"
    "console.log(JSON.stringify({fns,extras,consts,ctypes}));"
)
env3 = dict(os.environ)
env3["CD_DRAG_JS"] = os.path.join(EDITOR_DIR, "drag-reorder.js")
env3["CD_DRAG_CONST_NAMES"] = json.dumps(list(DRAG_REORDER_CONSTS.keys()))
pr3 = subprocess.run(["node", "-e", probe_drag], cwd=PKG, capture_output=True, text=True,
                     encoding="utf-8", errors="replace", env=env3)
surface3 = {}
drag_ok = pr3.returncode == 0
if drag_ok:
    try:
        surface3 = json.loads((pr3.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        drag_ok = False
check("vm 加载 drag-reorder 产物并提取导出面", drag_ok,
      tail(pr3.stdout + "\n" + pr3.stderr))
if drag_ok:
    check("drag-reorder 顶层函数名集合等于基线（仅 enableDragReorder）",
          surface3.get("fns") == DRAG_REORDER_FUNCTIONS,
          f"实际 {surface3.get('fns')}")
    check("drag-reorder 没有额外非函数全局（无 tsc helper）",
          surface3.get("extras") == [], str(surface3.get("extras")))
    consts3 = surface3.get("consts") or {}
    bad_consts3 = {k: consts3.get(k) for k, v in DRAG_REORDER_CONSTS.items()
                   if consts3.get(k) != v or (surface3.get("ctypes") or {}).get(k) != "number"}
    check("drag-reorder 的 3 个顶层 const 可解析且值不变",
          not bad_consts3, str(bad_consts3))

# 3e. splitter.js 导出面：带 DOM/localStorage 桩的独立沙箱加载，核对 13 函数 + 3 常量
probe_splitter = (
    "const vm=require('vm'),fs=require('fs');"
    "const store=new Map();"
    "const sb={"
    "window:{matchMedia:()=>({matches:true}),addEventListener(){},removeEventListener(){},innerWidth:1280},"
    "document:{getElementById:()=>null,body:{classList:{add(){},remove(){}}}},"
    "localStorage:{getItem:(k)=>(store.has(k)?store.get(k):null),"
    "setItem:(k,v)=>store.set(k,String(v)),removeItem:(k)=>store.delete(k)}"
    "};"
    "vm.createContext(sb);"
    "const base=new Set(Object.keys(sb));"
    "vm.runInContext(fs.readFileSync(process.env.CD_SPLITTER_JS,'utf8'),sb);"
    "const keys=Object.keys(sb).filter(k=>!base.has(k));"
    "const fns=keys.filter(k=>typeof sb[k]==='function').sort();"
    "const extras=keys.filter(k=>typeof sb[k]!=='function');"
    "const names=JSON.parse(process.env.CD_SPLITTER_CONST_NAMES);"
    "const consts={};"
    "for(const n of names){consts[n]=JSON.parse(vm.runInContext('JSON.stringify('+n+')',sb));}"
    "console.log(JSON.stringify({fns,extras,consts}));"
)
env4 = dict(os.environ)
env4["CD_SPLITTER_JS"] = os.path.join(EDITOR_DIR, "splitter.js")
env4["CD_SPLITTER_CONST_NAMES"] = json.dumps(list(SPLITTER_CONSTS.keys()))
pr4 = subprocess.run(["node", "-e", probe_splitter], cwd=PKG, capture_output=True, text=True,
                     encoding="utf-8", errors="replace", env=env4)
surface4 = {}
sp_ok = pr4.returncode == 0
if sp_ok:
    try:
        surface4 = json.loads((pr4.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        sp_ok = False
check("vm 加载 splitter 产物并提取导出面", sp_ok, tail(pr4.stdout + "\n" + pr4.stderr))
if sp_ok:
    check("splitter 顶层函数名集合等于热身基线（13 个）",
          surface4.get("fns") == SPLITTER_FUNCTIONS,
          f"多出 {sorted(set(surface4.get('fns') or []) - set(SPLITTER_FUNCTIONS))} "
          f"缺少 {sorted(set(SPLITTER_FUNCTIONS) - set(surface4.get('fns') or []))}")
    check("splitter 没有额外非函数全局（无 tsc helper）",
          surface4.get("extras") == [], str(surface4.get("extras")))
    consts4 = surface4.get("consts") or {}
    bad_consts4 = {k: consts4.get(k) for k, v in SPLITTER_CONSTS.items()
                   if consts4.get(k) != v}
    check("splitter 的 3 个顶层 const 值不变（PANE_FIXED_WIDTH=40 等）",
          not bad_consts4, str(bad_consts4))

# 4. 产物 node --check + 模块痕迹扫描 + 来源注释
for name in GENERATED:
    path = os.path.join(EDITOR_DIR, name)
    if not os.path.isfile(path):
        check(f"{name} 可 node --check", False, "产物不存在")
        continue
    nc = run_node(["--check", path])
    check(f"{name} 通过 node --check（未误加 export/import）",
          nc.returncode == 0, tail(nc.stdout + "\n" + nc.stderr))
    text = open(path, encoding="utf-8").read()
    lines = text.splitlines()
    check(f"{name} 首行是 \"use strict\";", bool(lines) and lines[0] == '"use strict";',
          repr(lines[0] if lines else ""))
    check(f"{name} 在 strict 后保留来源注释",
          len(lines) > 1 and lines[1].startswith("/*"), repr(lines[1] if len(lines) > 1 else ""))
    traces = []
    for i, line in enumerate(lines, 1):
        if (line.startswith("import ") or line.startswith("export ")
                or "Object.defineProperty(exports" in line
                or "module.exports" in line or "__esModule" in line):
            traces.append(f"{i}:{line.strip()[:60]}")
    check(f"{name} 无 import/export/CommonJS 痕迹", not traces, "; ".join(traces))

# 5. 所有 editor/*.js 逐个 node --check；画布扩展 ES module 归类仍有效
for f in sorted(os.listdir(EDITOR_DIR)):
    if not f.endswith(".js"):
        continue
    p = os.path.join(EDITOR_DIR, f)
    r = run_node(["--check", p])
    check(f"editor/{f} 通过 node --check", r.returncode == 0,
          tail(r.stdout + "\n" + r.stderr))
hotkey = os.path.join(PKG, "js", "caption_editor_hotkey.js")
r = run_node(["--check", hotkey])
check("js/caption_editor_hotkey.js 通过 node --check（js/package.json type: module 生效）",
      r.returncode == 0, tail(r.stdout + "\n" + r.stderr))

print("\n" + "=" * 68)
if failures:
    print(f"失败 {len(failures)} 项：")
    for f in failures:
        print("  -", f)
    print("提示：改过 src/editor/*.ts 后在包根运行 `npm run build` 更新产物。")
    sys.exit(1)
print("全部通过")
