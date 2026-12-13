/**
 * @license MIT
 * Copyright © 2025 程序小袁_2573. All rights reserved.
 * Licensed under MIT (https://opensource.org/licenses/MIT)
 *
 * Web 版本地服务适配层
 *
 * 当运行在纯浏览器环境（而非 Electron）时，本模块会向 window.electronAPI
 * 挂载一套基于 fetch() 的实现，对接 server.py 提供的 REST 接口。
 * 这样上层所有 Vue 组件与渲染逻辑都无需改动。
 */

/* eslint-disable */
/* eslint-disable @typescript-eslint/no-explicit-any */

import JSZip from "jszip";
import convertManager from "@/managers/main/convert";
import { Chart } from "@/models/rpe/chart";
import { BPM } from "@/models/rpe/beats";

/** 服务端根地址：可通过 window.__PHIEDIT_SERVER__ 自定义，默认为同源 */
function getServerBase(): string {
    const custom = (window as any).__PHIEDIT_SERVER__;
    if (typeof custom === "string" && custom) return custom.replace(/\/$/, "");
    return "";
}

function api(path: string): string {
    return `${getServerBase()}/api/${path}`;
}

async function getJson<T = any>(path: string, params?: Record<string, string>): Promise<T> {
    const url = new URL(api(path), window.location.origin);
    if (params) {
        for (const [k, v] of Object.entries(params)) {
            if (v !== undefined && v !== null) url.searchParams.set(k, v);
        }
    }
    const res = await fetch(url.toString());
    const text = await res.text();
    const data = text ? JSON.parse(text) : {};
    if (!res.ok) throw new Error(data.error || `请求失败：${res.status}`);
    return data as T;
}

async function postJson<T = any>(path: string, body: unknown, params?: Record<string, string>): Promise<T> {
    const url = new URL(api(path), window.location.origin);
    if (params) {
        for (const [k, v] of Object.entries(params)) {
            if (v !== undefined && v !== null) url.searchParams.set(k, v);
        }
    }
    const res = await fetch(url.toString(), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body ?? {})
    });
    const text = await res.text();
    const data = text ? JSON.parse(text) : {};
    if (!res.ok) throw new Error(data.error || `请求失败：${res.status}`);
    return data as T;
}

/** base64 -> ArrayBuffer */
function base64ToArrayBuffer(b64: string | null | undefined): ArrayBuffer | undefined {
    if (!b64) return undefined;
    const binary = atob(b64);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
    return bytes.buffer;
}

/** 选取本地文件（返回 File 对象数组） */
function pickFiles(accept: string, multiple: boolean): Promise<File[]> {
    return new Promise((resolve) => {
        const input = document.createElement("input");
        input.type = "file";
        input.accept = accept;
        input.multiple = multiple;
        input.style.display = "none";
        document.body.appendChild(input);
        const cleanup = () => input.remove();
        input.addEventListener("change", () => {
            const files = input.files ? Array.from(input.files) : [];
            cleanup();
            resolve(files);
        });
        // 用户取消时（focus 回到窗口后没有 change）兜底
        window.addEventListener("focus", function onFocus() {
            window.removeEventListener("focus", onFocus);
            setTimeout(() => {
                if (document.body.contains(input)) {
                    cleanup();
                    resolve([]);
                }
            }, 500);
        });
        input.click();
    });
}

/** 用浏览器触发下载 */
function downloadBlob(blob: Blob, filename: string) {
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** 解析 info.txt（与 main/chartInfo.ts 规则一致） */
function parseInfoText(text: string): Record<string, string> {
    const info: Record<string, string> = {};
    for (const line of text.split(/[\r\n]+/g)) {
        const kv = line.split(":");
        if (kv.length < 2) continue;
        const key = kv[0].trim().toLowerCase();
        const value = kv.slice(1).join(":").trim();
        if (!key) continue;
        if (key === "illustrator") info.illustration = value;
        else info[key] = value;
    }
    return info;
}

/**
 * 官方谱面转谱：
 *  1. 读压缩包内 info.txt 取元数据
 *  2. 找到含有 judgeLineList 的官方谱面 JSON
 *  3. 调用 convertManager.convertOfficialToRpe 转为 RPE
 *  4. 用转换后的 RPE 谱面替换原谱面文件，重新打包
 * 返回新 zip 的 ArrayBuffer 与转谱过程中的错误信息。
 */
async function convertOfficialZip(buffer: ArrayBuffer): Promise<{ buffer: ArrayBuffer, errorMessages: string[] }> {
    const zip = await JSZip.loadAsync(buffer);
    const fileNames = Object.keys(zip.files).filter(n => !zip.files[n].dir);
    const normalize = (n: string) => n.replace(/\\/g, "/");

    // info.txt 元数据
    const meta: Record<string, string> = {};
    const infoEntry = fileNames.find(n => normalize(n).toLowerCase().endsWith("info.txt"));
    if (infoEntry) {
        const text = await zip.files[infoEntry].async("text");
        Object.assign(meta, parseInfoText(text));
    }

    // 找官方谱面：含 judgeLineList 数组的 json
    let chartEntry: string | undefined;
    let officialChart: any;
    for (const n of fileNames) {
        if (!/\.(json|pec)$/i.test(n)) continue;
        try {
            const obj = JSON.parse(await zip.files[n].async("text"));
            if (obj && Array.isArray(obj.judgeLineList)) {
                chartEntry = n;
                officialChart = obj;
                break;
            }
        }
        catch {
            continue;
        }
    }
    if (!chartEntry || !officialChart) {
        throw new Error("未能在压缩包中找到官方谱面文件（缺少 judgeLineList）");
    }

    const result = convertManager.convertOfficialToRpe(officialChart, {
        version: "0.3.0",
        meta: {
            name: meta.name,
            charter: meta.charter,
            composer: meta.composer,
            illustration: meta.illustration,
            level: meta.level
        }
    });

    // 用 RPE 谱面覆盖原谱面文件
    zip.file(chartEntry, JSON.stringify(result.chart));

    const out = await zip.generateAsync({ type: "arraybuffer" });
    return { buffer: out, errorMessages: result.errorMessages };
}

/**
 * 构建 Web 版 electronAPI 实现。
 * 注意：只覆盖 Electron 版用到的接口，签名保持兼容。
 */
export function createWebElectronAPI(): Record<string, any> {
    const listeners: Record<string, Set<(event: unknown, ...args: any[]) => void>> = {};

    const emit = (name: string, ...args: any[]) => {
        listeners[name]?.forEach(cb => cb({}, ...args));
    };

    const selfApi: Record<string, any> = {
        // ---------- 只读 ----------
        getVersion: async () => (await getJson<{ version: string }>("version")).version,

        readTips: async () => (await getJson<{ tips: string }>("tips")).tips,

        readChartList: async () => (await getJson<{ chartList: string[] }>("chart-list")).chartList,

        readAllCharts: async () => {
            const { chartList } = await getJson<{ chartList: string[] }>("chart-list");
            const infos: Record<string, any> = {};
            await Promise.all(chartList.map(async (id) => {
                try {
                    infos[id] = (await getJson<{ info: any }>("chart-info", { chartId: id })).info;
                }
                catch {
                    infos[id] = null;
                }
            }));
            return infos;
        },

        readChartInfo: async (chartId: string) =>
            (await getJson<{ info: any }>("chart-info", { chartId })).info,

        loadChart: async (chartId: string) => {
            const data = await getJson<any>("load-chart", { chartId });
            const textures: Record<string, ArrayBuffer> = {};
            for (const [k, v] of Object.entries(data.textures || {})) {
                textures[k] = base64ToArrayBuffer(v as string)!;
            }
            return {
                musicData: base64ToArrayBuffer(data.musicData),
                backgroundData: base64ToArrayBuffer(data.backgroundData),
                chartContent: data.chartContent ?? "",
                textures,
                extraContent: data.extraContent ?? undefined
            };
        },

        loadResourcePackage: async () => {
            const res = await fetch(`${getServerBase()}/api/resource-package`);
            if (!res.ok) throw new Error("加载默认资源包失败");
            return await res.arrayBuffer();
        },

        loadShaderFile: async (shaderName: string) =>
            await getJson<{ vsh: string | null, fsh: string | null }>("shader", { name: shaderName }),

        loadSettings: async () => (await getJson<{ settings: object }>("settings")).settings,

        readExportFolderInfo: async (folderPath: string) =>
            await getJson<{ exists: boolean, files: string[] }>("export-folder-info", { folderPath }),

        getCacheSize: async () => (await getJson<{ size: number }>("cache-size")).size,

        // ---------- 写入 ----------
        saveChart: async (chartId: string, chartContent: string, extraContent?: string) =>
            postJson("save-chart", { chartId, chartContent, extraContent }),

        writeChartInfo: async (chartId: string, infoObj: object) =>
            postJson("write-chart-info", { chartId, info: infoObj }),

        saveSettings: async (settings: object) =>
            postJson("settings", { settings }),

        clearCache: async () => { await postJson("clear-cache", {}); },

        deleteChart: async (chartId: string) => postJson("delete-chart", {}, { chartId }),

        restoreChart: async (chartId: string) => {
            // Web 版暂不支持回收站恢复，直接返回成功占位
            void chartId;
        },

        permentlyDeleteChart: async (chartId: string) =>
            postJson("permanently-delete-chart", {}, { chartId }),

        renameChartId: async (chartId: string, newChartId: string) =>
            (await postJson<{ chartId: string }>("rename-chart-id", { chartId, newChartId })).chartId,

        openChartFolder: async (path: string) => { void path; },
        openTipsFolder: async () => { },
        openPath: async (path: string) => { void path; },

        openExternalLink: (url: string) => {
            window.open(url, "_blank", "noopener");
        },

        // ---------- 文件选择 / 上传 ----------

        /** 导入谱面：选择压缩包后上传 */
        /** 导入谱面：仅选择压缩包并暂存，真正的上传在 importChart(path, format) 中进行（这样能拿到用户选的格式） */
        showOpenChartDialog: async (multiple?: boolean) => {
            const files = await pickFiles(".zip,.pez,.json,.pec", Boolean(multiple));
            if (files.length === 0) return multiple ? [] : null;
            files.forEach(f => fileCache.set(f.name, f));
            return files.map(f => f.name);
        },

        /** 兼容 Electron 版签名：chartPackagePath 为 showOpenChartDialog 返回的文件名，format 为用户选择的格式 */
        importChart: async (chartPackagePath: string, format?: string) => {
            const file = fileCache.get(chartPackagePath);
            if (!file) throw new Error(`找不到待导入的谱面文件：${chartPackagePath}`);

            let buffer = await file.arrayBuffer();
            let convertErrorMessages: string[] = [];

            // 官方格式：先在浏览器端完成转谱（convert.ts 是纯逻辑，不依赖 electron），
            // 再把转好的 RPE 谱面重新打包上传，避免在 Python 端重复实现转谱算法。
            if (format === "official") {
                const converted = await convertOfficialZip(buffer);
                buffer = converted.buffer;
                convertErrorMessages = converted.errorMessages;
            }

            const res = await fetch(api("import-chart") + `?format=${encodeURIComponent(format || "rpe")}`, {
                method: "POST",
                headers: { "Content-Type": "application/octet-stream" },
                body: buffer
            });
            const data = await res.json();
            if (!res.ok) throw new Error(data.error || "导入失败");
            fileCache.delete(chartPackagePath);
            return {
                chartId: data.chartId as string,
                convertErrorMessages,
                convertLogPath: undefined
            };
        },

        /** 兼容 Electron 版：返回文件路径数组；Web 版返回文件名数组，文件对象存入 fileCache */
        showOpenMusicDialog: async (multiple?: boolean) => {
            const files = await pickFiles("audio/*", Boolean(multiple));
            files.forEach(f => fileCache.set(f.name, f));
            if (files.length === 0) return multiple ? [] : null;
            return files.map(f => f.name);
        },

        showOpenImageDialog: async (multiple?: boolean) => {
            const files = await pickFiles("image/*", Boolean(multiple));
            files.forEach(f => fileCache.set(f.name, f));
            if (files.length === 0) return multiple ? [] : null;
            return files.map(f => f.name);
        },

        showSaveDialog: async (name: string) => name,
        showSaveVideoDialog: async (name: string) => name,
        showOpenDirectoryDialog: async (_defaultPath?: string) => null,

        /** 新增谱面：上传音乐、背景，以及由前端 Chart 类生成的空谱面 JSON */
        addChart: async (musicPath: string, backgroundPath: string, name: string) => {
            const music = fileCache.get(musicPath);
            const background = fileCache.get(backgroundPath);
            if (!music || !background) throw new Error("未选择音乐或背景文件");

            // 与 Electron 版 add.ts 中的 createAnEmptyChart 保持一致
            const chart = new Chart({}, "0.3.0");
            chart.BPMList.push(new BPM({ bpm: 120, startTime: [0, 0, 1] }));
            chart.META.name = name;

            const form = new FormData();
            form.append("name", name);
            form.append("music", music, music.name);
            form.append("background", background, background.name);
            form.append("chartContent", JSON.stringify(chart.toObject()));

            const res = await fetch(api("add-chart"), { method: "POST", body: form });
            const data = await res.json();
            if (!res.ok) throw new Error(data.error || "新建谱面失败");
            fileCache.delete(musicPath);
            fileCache.delete(backgroundPath);
            return data.chartId as string;
        },

        addTextures: async (chartId: string, texturePaths: string[]) => {
            const form = new FormData();
            const result: Record<string, ArrayBuffer> = {};
            for (const p of texturePaths) {
                const file = fileCache.get(p);
                if (!file) continue;
                form.append("texture", file, file.name);
                result[file.name] = await file.arrayBuffer();
            }
            const res = await fetch(api("add-textures") + `?chartId=${encodeURIComponent(chartId)}`, {
                method: "POST",
                body: form
            });
            if (!res.ok) {
                const data = await res.json().catch(() => ({}));
                throw new Error(data.error || "添加贴图失败");
            }
            return result;
        },

        /** 导出谱面：由服务端打包 zip 后触发下载 */
        exportChart: async (chartId: string, targetPath?: string) => {
            const res = await fetch(api("export-chart"), {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ chartId })
            });
            if (!res.ok) {
                const data = await res.json().catch(() => ({}));
                throw new Error(data.error || "导出失败");
            }
            const blob = await res.blob();
            downloadBlob(blob, targetPath || `${chartId}.zip`);
        },

        batchExportCharts: async (folderPath: string, requests: Array<{ chartId: string, fileName: string }>) => {
            void folderPath;
            for (const req of requests) {
                // 逐个下载（浏览器不支持静默写入文件夹）
                await selfApi.exportChart(req.chartId, req.fileName);
            }
        },

        // ---------- 日志 ----------
        openLog: async (fileName: string) => `${fileName}`,
        addLog: async (message: string) => {
            // 浏览器端仅输出到控制台；服务端日志由 server.py 自身维护
            console.log("[Phiedit Log]", message);
        },
        closeLog: async () => { },

        // ---------- 视频渲染（Web 版暂不支持）----------
        startVideoRendering: async () => {
            throw new Error("网页版暂不支持离线视频渲染");
        },
        sendFrameData: async () => { },
        finishVideoRendering: async () => { },
        cancelVideoRendering: async () => { },
        addHitSounds: async () => { },

        // ---------- 更新 ----------
        checkForUpdates: async () => { },
        downloadUpdate: async () => { },
        quitAndInstall: async () => { },

        onUpdateChecking: () => () => { },
        onUpdateAvailable: () => () => { },
        onUpdateNotAvailable: () => () => { },
        onUpdateDownloadProgress: () => () => { },
        onUpdateDownloaded: () => () => { },
        onUpdateError: () => () => { },

        // ---------- 事件总线 ----------
        onWindowFocus: (callback: () => void) => {
            const handler = () => callback();
            window.addEventListener("focus", handler);
            return () => window.removeEventListener("focus", handler);
        },

        onWindowBlur: (callback: () => void) => {
            const handler = () => callback();
            window.addEventListener("blur", handler);
            return () => window.removeEventListener("blur", handler);
        },

        on: (name: string, callback: (event: unknown, ...args: any[]) => void) => {
            (listeners[name] ??= new Set()).add(callback);
        },

        off: (name: string, callback: (event: unknown, ...args: any[]) => void) => {
            listeners[name]?.delete(callback);
        },

        // 内部使用
        _emit: emit
    };

    return selfApi;
}

/** 暂存用户选择的 File 对象（key 为文件名），供 addChart / addTextures 使用 */
export const fileCache = new Map<string, File>();

/**
 * 在 main.ts 中调用：若当前不是 Electron 环境，则注入 Web 适配实现。
 */
export function installWebAdapterIfNeeded() {
    if ((window as any).electronAPI) return false;
    const api = createWebElectronAPI();
    (window as any).electronAPI = api;
    console.info("[Phiedit Web] 已启用 Web 本地服务适配层");
    return true;
}
