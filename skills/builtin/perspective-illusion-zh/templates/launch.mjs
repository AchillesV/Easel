// launch.mjs —— 三个渲染脚本共用的浏览器启动。
//
// 默认后端 HeadlessChromium（Playwright 的 chromium-headless-shell）没有真 GPU，
// WebGL 会落到 SwiftShader 纯 CPU 软渲：本机实测同一场景 1212ms/帧，而真 GPU 132ms/帧。
// 所以 Windows 上优先拉起"全量 chromium + ANGLE D3D11"，失败才回落软渲。
// macOS 用 --use-angle=metal。
export async function launchBrowser(chromium, { forceCpu = false } = {}) {
  if (process.platform === "darwin") {
    return { browser: await chromium.launch({ args: ["--use-angle=metal"] }), gpu: true };
  }
  if (!forceCpu) {
    try {
      const browser = await chromium.launch({
        channel: "chromium",
        args: ["--use-angle=d3d11", "--ignore-gpu-blocklist", "--enable-gpu", "--disable-gpu-sandbox"],
      });
      return { browser, gpu: true };
    } catch (e) {
      console.error(`[gpu] 全量 chromium 启动失败，回落软渲：${String(e.message).split("\n")[0]}`);
    }
  }
  return { browser: await chromium.launch(), gpu: false };
}

// 报告实际落到的 WebGL 后端。打印出 SwiftShader 就是没走成 GPU。
export const backendOf = (page) => page.evaluate(() => {
  const el = document.querySelector("#gl, canvas");
  if (!el) return "NO CANVAS";
  const c = el.getContext("webgl2") || el.getContext("webgl");
  if (!c) return "NO CONTEXT";
  const ext = c.getExtension("WEBGL_debug_renderer_info");
  return ext ? c.getParameter(ext.UNMASKED_RENDERER_WEBGL) : c.getParameter(c.RENDERER);
});
