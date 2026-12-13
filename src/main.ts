/**
 * @license MIT
 * Copyright © 2025 程序小袁_2573. All rights reserved.
 * Licensed under MIT (https://opensource.org/licenses/MIT)
 */

import { createApp } from "vue";
import ElementPlus from "element-plus";
import "element-plus/dist/index.css";
import * as ElementPlusIconsVue from "@element-plus/icons-vue";
import Root from "./Root.vue";
import router from "./router";
import { installWebAdapterIfNeeded } from "./webAdapter";

// 非 Electron 环境（纯浏览器）下，安装基于本地服务的 electronAPI 适配层
installWebAdapterIfNeeded();

const app = createApp(Root);
for (const [key, component] of Object.entries(ElementPlusIconsVue)) {
    app.component(key, component);
}
app
    .use(ElementPlus)
    .use(router)
    .mount("#app");