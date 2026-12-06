#!/usr/bin/env bash
# fetch-assets.sh — 补拉安装时被裁剪的样例资源
#
# 安装本技能时为了控制体积（566MB → 20MB），排除了 assets/ 下的媒体文件：
#   assets/b-audio-library/audio/**   （248MB 音乐库）
#   assets/**/*.mp4                    （approved 样例成片）
#   assets/**/*.{png,jpg,jpeg,webp}    （参考图 / 基线截图）
#   assets/**/*.{wav,mp3,m4a}          （回放音轨）
#
# SKILL.md 里少数地方要求「首次预览前观看 approved sample」，那些文件就在这里补。
#
# 用法：
#   bash fetch-assets.sh list                    # 列出可补拉的目录及体积
#   bash fetch-assets.sh b5/local-baselines      # 补拉某个子目录（相对 assets/）
#   bash fetch-assets.sh b-audio-library/audio   # 补拉音乐库（很大）
#   bash fetch-assets.sh --all                   # 补拉全部（约 550MB，慎用）
#
# 代理：默认走 127.0.0.1:7897（国内直连 GitHub 多为超时）。可用 PROXY 覆盖：
#   PROXY= bash fetch-assets.sh b5/local-baselines   # 置空表示直连
set -uo pipefail

REPO="kaomei/stickman-video-director"
BRANCH="main"
PREFIX="skills/directing-stickman-videos"
HERE="$(cd "$(dirname "$0")" && pwd)"
PROXY="${PROXY-http://127.0.0.1:7897}"
CURL=(curl -sfL --retry 2 --connect-timeout 20)
[ -n "$PROXY" ] && CURL+=(-x "$PROXY")

command -v node >/dev/null 2>&1 || { echo "✗ 需要 node（解析 GitHub API JSON）"; exit 1; }

TREE="$("${CURL[@]}" "https://api.github.com/repos/$REPO/git/trees/$BRANCH?recursive=1")" || {
  echo "✗ 拉取目录树失败。检查网络/代理（PROXY=$PROXY）"; exit 1; }

case "${1:-}" in
  ""|-h|--help)
    sed -n '2,28p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
  list)
    echo "$TREE" | node -e '
      let s="";process.stdin.on("data",d=>s+=d).on("end",()=>{
        const P="skills/directing-stickman-videos/assets/";
        const t=JSON.parse(s).tree.filter(x=>x.type==="blob"&&x.path.startsWith(P));
        const g={};t.forEach(x=>{const k=x.path.slice(P.length).split("/")[0];g[k]=g[k]||{n:0,b:0};g[k].n++;g[k].b+=x.size});
        console.log("assets 下各目录（全部 / 已装）：");
        Object.entries(g).sort((a,b)=>b[1].b-a[1].b).forEach(([k,v])=>{
          const fs=require("fs"), p=process.cwd();
          const local=v.n-(v.n*0); // 仅用于展示，实际已装量见下
          console.log(`  ${(v.b/1048576).toFixed(1).padStart(7)} MB  ${String(v.n).padStart(4)} 个  assets/${k}`);
        });
        console.log("\n补拉示例：bash fetch-assets.sh b5/local-baselines");
      })'; exit 0 ;;
  --all)
    TARGET="" ;;
  *)
    TARGET="$1" ;;
esac

echo "$TREE" | TARGET="$TARGET" PREFIX="$PREFIX" node -e '
  let s="";process.stdin.on("data",d=>s+=d).on("end",()=>{
    const t=JSON.parse(s).tree.filter(x=>x.type==="blob"&&x.path.startsWith(process.env.PREFIX+"/assets/"));
    const target=process.env.TARGET;
    const sel=t.filter(x=>!target||x.path.startsWith(process.env.PREFIX+"/assets/"+target.replace(/^assets\//,"")));
    console.log(sel.map(x=>x.path).join("\n"));
  })' > /tmp/_fa_list.$$ || { echo "✗ 生成清单失败"; exit 1; }

N=$(wc -l < /tmp/_fa_list.$$ | tr -d ' ')
[ "$N" = "0" ] && { echo "✗ 没有匹配的文件（路径是相对 assets/ 的，例如 b5/local-baselines）"; rm -f /tmp/_fa_list.$$; exit 1; }
echo "→ 准备补拉 $N 个文件到 $HERE"

ok=0; fail=0
while IFS= read -r p; do
  rel="${p#"$PREFIX"/}"
  dest="$HERE/$rel"
  mkdir -p "$(dirname "$dest")"
  if "${CURL[@]}" -o "$dest" "https://raw.githubusercontent.com/$REPO/$BRANCH/$p"; then
    ok=$((ok+1))
  else
    fail=$((fail+1)); rm -f "$dest"; echo "  ! 失败：$rel"
  fi
  [ $((ok % 25)) -eq 0 ] && [ "$ok" -gt 0 ] && echo "  …已下 $ok / $N"
done < /tmp/_fa_list.$$
rm -f /tmp/_fa_list.$$

echo "✓ 完成：成功 $ok，失败 $fail"
[ "$fail" -gt 0 ] && exit 1 || exit 0
