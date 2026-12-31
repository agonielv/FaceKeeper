// Runs only in a disposable copy, inside the real Windows WebView2 window.
// Use the ordinary controls and record milestones through the settings API.
(async () => {
  let phase = "启动";
  const { photos, batch, model } = window.fixture;
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const mark = async (step) => {
    phase = step;
    await api("settings", { save: { step } });
  };
  const wait = async (predicate, description) => {
    const end = Date.now() + 30000;
    while (!predicate()) {
      if (Date.now() > end) throw new Error("等待超时 " + description);
      await sleep(50);
    }
  };
  const click = async (action, value) => {
    const selector = '[data-do="' + action + '"]' +
      (value === undefined ? '' : '[data-v="' + value + '"]') + ':not([disabled])';
    await wait(() => document.querySelector(selector), selector);
    document.querySelector(selector).click();
  };
  const start = async (folder) => {
    await click("go", "new");
    await wait(() => document.querySelector("#main-model")?.textContent === model, model);
    document.querySelector("#roots").value = folder;
    await click("start");
  };
  const image = async (selector) => {
    await wait(() => {
      const img = document.querySelector(selector);
      return img?.src.startsWith("data:image/jpeg") && img.naturalWidth > 0;
    }, selector);
  };
  try {
    await wait(() => desktop && models?.yunet.ready && !pending.size, "窗口消息");
    await mark("模型检查");
    if (stream || heartbeat) throw new Error("意外的浏览器连接");
    if (model === "SCRFD-10G" && !models.scrfd.bundled) throw new Error("内置模型未加载");
    window.confirm = () => true;
    await wait(() => !navigator.onLine, "离线状态");
    await mark("离线扫描");
    await start(photos);
    await wait(() => document.querySelector(".badge.done"), "小批量扫描");
    if (task().face !== 1 || task().none !== 1 || modelFor(task()) !== model)
      throw new Error("识别分类或模型不符");
    await mark("缩略图与预览");
    await click("filter", "all");
    await image(".photo:has(.face) img");
    await image(".photo:has(.none) img");
    document.querySelector(".photo .face").click();
    await image(".preview img");
    await wait(() => document.querySelector(".preview .box"), "人脸框");
    await click("close");
    await mark("暂停扫描");
    await start(batch);
    await click("control", "pause");
    await wait(() => document.querySelector(".badge.paused"), "任务暂停");
    await mark("删除暂停任务");
    await click("deleteTask");
    await click("confirmDelete");
    await wait(() => document.querySelectorAll(".record").length === 1, "删除暂停记录");
    await mark("清空记录");
    await click("clearHistory");
    await click("confirmClear");
    await wait(() => !jobs.length && !document.querySelector(".record"), "清除历史");
    await mark("passed");
    await click("exit");
  } catch (err) {
    await mark(phase + " — " + err.message);
    await api("exit");
  }
})();
