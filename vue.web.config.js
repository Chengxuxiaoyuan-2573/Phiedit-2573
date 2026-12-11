/**
 * 纯 Web 版构建配置（不使用 electron-builder 插件）
 *
 * 用法：npx vue-cli-service build --config vue.web.config.js
 *
 * 本配置针对低内存环境（如手机 proot 容器）做了极限压缩：
 *  - 关闭 source map
 *  - 关闭并行构建 / 多线程
 *  - 关闭 ESLint / TS 类型检查插件（类型已单独用 tsc --noEmit 验证过）
 *  - 使用单进程 terser，避免多核带来的额外内存开销
 */
const { defineConfig } = require("@vue/cli-service");

module.exports = defineConfig({
    transpileDependencies: true,
    publicPath: "./",
    productionSourceMap: false,
    lintOnSave: false,
    parallel: false,

    configureWebpack: {
        // 低内存环境禁止开启多线程 loader
        module: {},
        optimization: {
            minimize: true,
            concatenateModules: false,
            splitChunks: false,
            nodeEnv: "production"
        }
    },

    chainWebpack: (config) => {
        // 彻底关闭 ESLint（低内存 + 避免风格规则阻塞构建）
        config.plugins.delete("eslint");
        // 同时移除 eslint-loader 规则（插件删除后规则可能仍存在）
        config.module.rules.delete("eslint");
        if (config.module.rules.has("eslint-loader")) {
            config.module.rules.delete("eslint-loader");
        }

        // 移除 typescript 类型检查插件（类型已用 tsc --noEmit 单独验证）
        config.plugins.delete("fork-ts-checker");

        // 关闭 prefetch / preload 提示，减少产物数量
        config.plugins.delete("prefetch");
        config.plugins.delete("preload");
    }
});
