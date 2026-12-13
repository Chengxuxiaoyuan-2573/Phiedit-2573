<!-- Copyright © 2025 程序小袁_2573. All rights reserved. -->
<!-- Licensed under MIT (https://opensource.org/licenses/MIT) -->

<template>
    <!-- 由于要使用 top-level-await，所以要用 Suspense -->
    <Suspense>
        <RouterView />
    </Suspense>
    <ElDialog v-model="isShow">
        <template #header>
            检查更新
        </template>
        <template #default>
            <!-- State-based content rendering -->
            <div
                v-if="updateState === UpdateState.CHECKING"
                class="update-dialog-content"
            >
                正在检查更新...
            </div>
            <div
                v-else-if="updateState === UpdateState.AVAILABLE"
                class="update-dialog-content"
            >
                <p>发现新版本：{{ updateInfo?.version }}</p>
                <p>更新日期：{{ updateInfo?.releaseDate }}</p>
                <br>
                <div>
                    更新内容：
                    <!-- eslint-disable-next-line vue/no-v-html -->
                    <pre v-html="safeReleaseNotes" />
                </div>
                <MyButton
                    type="success"
                    @click="downloadUpdate"
                >
                    立即下载
                </MyButton>
            </div>
            <div
                v-else-if="updateState === UpdateState.NOT_AVAILABLE"
                class="update-dialog-content"
            >
                <p>当前已是最新版本：{{ updateInfo?.version }}</p>
            </div>
            <div
                v-else-if="updateState === UpdateState.DOWNLOADING"
                class="update-dialog-content"
            >
                下载进度: {{ MathUtils.formatData(downloadProgress!.transferred) }} / {{
                    MathUtils.formatData(downloadProgress!.total) }}
                <ElProgress :percentage="Math.round(downloadProgress?.percent || 0)" />
            </div>
            <div
                v-else-if="updateState === UpdateState.DOWNLOADED"
                class="update-dialog-content"
            >
                下载完成！点击下方按钮退出软件，并开始安装。
                <MyButton
                    type="success"
                    @click="quitAndInstall"
                >
                    退出并安装
                </MyButton>
            </div>
            <div
                v-else-if="updateState === UpdateState.ERROR"
                class="update-dialog-content"
            >
                更新失败：
                <span v-if="error?.message.includes('net::ERR_CONNECTION_RESET')">
                    连接已中断，请检查你与 Github 的网络连接
                </span>
                <span v-else-if="error?.message.includes('net::ERR_CONNECTION_TIMED_OUT')">
                    连接超时，请检查你与 Github 的网络连接
                </span>
                <span v-else-if="error?.message.includes('net::ERR_INTERNET_DISCONNECTED')">
                    未连接到互联网
                </span>
                <p class="error-message">
                    {{ error?.message }}
                </p>
                <MyButton
                    type="primary"
                    @click="checkForUpdates()"
                >
                    点击重试
                </MyButton>
            </div>
        </template>
    </ElDialog>
</template>
<script setup lang="ts">
import { ElDialog, ElLoading, ElMessage, ElProgress } from "element-plus";
import { RouterView } from "vue-router";
import { computed, onMounted, provide, ref } from "vue";
import { UpdateInfo, ProgressInfo } from "electron-updater";
import MyButton from "./myElements/MyButton.vue";
import DOMPurify from "dompurify";
import { Replace } from "./tools/typeTools";
import MathUtils from "./tools/mathUtils";
import router from "./router";
defineOptions({
    name: "MainRoot"
});

let loadingInstance: ReturnType<typeof ElLoading.service> | null = null;
const isShow = ref(false);

const safeReleaseNotes = computed(() => {
    if (!updateInfo.value?.releaseNotes) return "";

    return DOMPurify.sanitize(updateInfo.value.releaseNotes);
});

function loadStart() {
    loadingInstance = ElLoading.service({
        lock: true,
        text: "加载中...",
        background: "rgba(255, 255, 255, 0.3)"
    });
}

function loadEnd() {
    loadingInstance?.close();
    loadingInstance = null;
}

provide("loadStart", loadStart);
provide("loadEnd", loadEnd);
provide("showUpdateDialog", showUpdateDialog);

enum UpdateState {
    IDLE = "idle",
    CHECKING = "checking",
    AVAILABLE = "available",
    NOT_AVAILABLE = "not-available",
    DOWNLOADING = "downloading",
    DOWNLOADED = "downloaded",
    ERROR = "error"
}

const updateState = ref<UpdateState>(UpdateState.IDLE);
const updateInfo = ref<Replace<UpdateInfo, "releaseNotes", string> | null>(null);
const downloadProgress = ref<ProgressInfo | null>(null);
const error = ref<Error | null>(null);

function showUpdateDialog() {
    if (!isShow.value) {
        isShow.value = true;
    }
}

function checkForUpdates() {
    window.electronAPI.checkForUpdates();
}

function downloadUpdate() {
    window.electronAPI.downloadUpdate();
}

function quitAndInstall() {
    window.electronAPI.quitAndInstall();
}

window.electronAPI.onUpdateChecking(() => {
    updateState.value = UpdateState.CHECKING;
});

window.electronAPI.onUpdateAvailable((info) => {
    updateState.value = UpdateState.AVAILABLE;
    updateInfo.value = info;
    showUpdateDialog();
});

window.electronAPI.onUpdateNotAvailable((info) => {
    updateState.value = UpdateState.NOT_AVAILABLE;
    updateInfo.value = info;
});

window.electronAPI.onUpdateDownloadProgress((progress) => {
    updateState.value = UpdateState.DOWNLOADING;
    downloadProgress.value = progress;
    showUpdateDialog();
});

window.electronAPI.onUpdateDownloaded((info) => {
    updateState.value = UpdateState.DOWNLOADED;
    updateInfo.value = info;
    showUpdateDialog();
});

window.electronAPI.onUpdateError((err) => {
    updateState.value = UpdateState.ERROR;
    error.value = err;
    console.error(err);
});

router.afterEach(() => {
    ElMessage.closeAll();
});

/* --------------------------------------------------------------------------
 * 全局强制横屏 + 全屏（触屏设备专用）
 *
 * 放在 Root 而不是编辑器里，这样首页、编辑器等所有界面都会生效。
 * -------------------------------------------------------------------------- */

/** 是否触屏设备 */
const isTouchDevice = "ontouchstart" in window || navigator.maxTouchPoints > 0;

/** 尝试锁定横屏 */
async function lockLandscapeOrientation() {
    try {
        const orientation = screen.orientation as ScreenOrientation & {
            lock?: (o: string) => Promise<void>;
        };

        if (orientation && typeof orientation.lock === "function") {
            await orientation.lock("landscape");
        }
    }
    catch {
        // 浏览器不支持或被拒绝（多数浏览器要求先进入全屏才允许锁定方向）
    }
}

/** 尝试进入全屏（对整个文档全屏，而不是某个局部元素） */
async function enterAppFullscreen() {
    if (document.fullscreenElement) return true;

    const targets: (HTMLElement | null)[] = [
        document.documentElement,
        document.body,
        document.getElementById("app")
    ];

    for (const target of targets) {
        if (!target) continue;
        try {
            await target.requestFullscreen();
            return true;
        }
        catch {
            // 继续尝试下一个目标
        }
    }
    return false;
}

/** 横屏 + 全屏一起做 */
async function applyLandscapeFullscreen() {
    if (!isTouchDevice) return;

    await enterAppFullscreen();

    // 全屏成功后再锁方向：部分浏览器只在全屏状态下允许锁定
    await lockLandscapeOrientation();
}

onMounted(() => {
    if (!isTouchDevice) return;

    // 进入应用时先试一次
    void applyLandscapeFullscreen();

    // 兜底：浏览器要求全屏必须由用户手势触发，
    // 首次触摸屏幕时（算作用户手势）再尝试一次
    const onFirstUserGesture = () => {
        document.removeEventListener("touchstart", onFirstUserGesture, true);
        document.removeEventListener("click", onFirstUserGesture, true);
        void applyLandscapeFullscreen();
    };

    document.addEventListener("touchstart", onFirstUserGesture, true);
    document.addEventListener("click", onFirstUserGesture, true);

    // 已在全屏状态下，如果用户退出全屏，下一次触摸再尝试恢复
    const onFullscreenChange = () => {
        if (!document.fullscreenElement) {
            document.addEventListener("touchstart", onFirstUserGesture, true);
            document.addEventListener("click", onFirstUserGesture, true);
        }
    };
    document.addEventListener("fullscreenchange", onFullscreenChange);

    // 屏幕旋转 / 尺寸变化时也尝试保持横屏
    const onOrientationChange = () => {
        void lockLandscapeOrientation();
    };
    window.addEventListener("orientationchange", onOrientationChange);
    window.addEventListener("resize", onOrientationChange);
});
</script>
<style scoped>
.update-dialog-content {
    display: flex;
    flex-direction: column;
}
</style>