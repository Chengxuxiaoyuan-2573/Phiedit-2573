/**
 * @license
 * Copyright © 2025 程序小袁_2573. All rights reserved.
 * Licensed under MIT (https://opensource.org/licenses/MIT)
 */

import { isString } from "lodash";

export default class MediaUtils {
    static playSound(this: AudioContext, audioBuffer: AudioBuffer, time = 0, volume = 1) {
        if (time >= audioBuffer.duration) return;
        const bufferSource = this.createBufferSource();
        bufferSource.buffer = audioBuffer;
        const gainNode = this.createGain();
        gainNode.gain.value = volume;
        bufferSource.connect(gainNode);
        gainNode.connect(this.destination);
        bufferSource.start(0, time);
        bufferSource.onended = () => {
            bufferSource.disconnect();
        };
        return bufferSource;
    }
    static async createAudioBuffer(this: AudioContext, arraybuffer: ArrayBuffer) {
        const audioBuffer = await this.decodeAudioData(arraybuffer);
        return audioBuffer;
    }
    static createMutedAudioBuffer(this: AudioContext, duration: number) {
        const sampleRate = this.sampleRate;
        const numberOfChannels = 2;
        const audioBuffer = this.createBuffer(numberOfChannels, sampleRate * duration, sampleRate);
        for (let channel = 0; channel < numberOfChannels; channel++) {
            const channelData = audioBuffer.getChannelData(channel);
            for (let i = 0; i < channelData.length; i++) {
                channelData[i] = 0;
            }
        }
        return audioBuffer;
    }
    static createImage(imageData: Blob | ArrayBuffer | string) {
        const objectUrl = (() => {
            if (isString(imageData)) {
                return imageData;
            }

            const blob = imageData instanceof Blob ? imageData : MediaUtils.arrayBufferToBlob(imageData);
            return URL.createObjectURL(blob);
        })();
        return new Promise<HTMLImageElement>((resolve, reject) => {
            const image = new Image();
            image.src = objectUrl;
            image.onload = () => {
                URL.revokeObjectURL(objectUrl);
                resolve(image);
            };

            image.onerror = (e) => {
                URL.revokeObjectURL(objectUrl);
                reject(e);
            };
        });
    }
    static createAudio(audioData: ArrayBuffer | Blob) {
        const blob = audioData instanceof Blob ? audioData : MediaUtils.arrayBufferToBlob(audioData);
        return new Promise<HTMLAudioElement>((resolve, reject) => {
            const objectUrl = URL.createObjectURL(blob);
            const audio = new Audio();
            audio.src = objectUrl;
            audio.oncanplay = () => {
                URL.revokeObjectURL(objectUrl);
                resolve(audio);
            };

            audio.onerror = (e) => {
                URL.revokeObjectURL(objectUrl);
                reject(e);
            };
        });
    }
    static createObjectURL(data: Blob | ArrayBuffer) {
        const blob = data instanceof Blob ? data : MediaUtils.arrayBufferToBlob(data);
        return new Promise<string>((resolve) => {
            const objectUrl = URL.createObjectURL(blob);
            window.addEventListener("beforeunload", () => {
                URL.revokeObjectURL(objectUrl);
            });
            resolve(objectUrl);
        });
    }
    static togglePlay(audio: HTMLAudioElement) {
        if (audio.paused) {
            audio.play();
        }
        else {
            audio.pause();
        }
    }
    static downloadText(text: string, fileName: string, mime = "text/plain") {
        const blob = new Blob([text], { type: mime });
        const a = document.createElement("a");
        const url = URL.createObjectURL(blob);
        a.href = url;
        a.download = fileName;
        a.click();
        URL.revokeObjectURL(url);
    }
    static arrayBufferToBlob(arrayBuffer: ArrayBuffer) {
        return new Blob([arrayBuffer], { type: MediaUtils.sniffMimeType(arrayBuffer) });
    }

    /**
     * 通过文件头（magic number）嗅探 MIME 类型。
     *
     * 为什么要这么做：`new Blob([buffer])` 不带 type 时，Electron 内的 Chromium
     * 会靠文件头自行识别，但手机浏览器 / WebView 更严格，缺少 MIME 会导致
     * <img>、<audio> 加载失败（表现为图片空白、音乐无声）。
     */
    /* eslint-disable no-magic-numbers, lines-around-comment, padding-line-between-statements */
    static sniffMimeType(data: ArrayBuffer): string {
        const bytes = new Uint8Array(data.slice(0, 16));
        const startsWith = (...signature: number[]) =>
            bytes.length >= signature.length && signature.every((b, i) => bytes[i] === b);
        const startsWithAscii = (ascii: string) =>
            startsWith(...Array.from(ascii, char => char.charCodeAt(0)));

        // 图片
        if (startsWith(0x89, 0x50, 0x4e, 0x47)) return "image/png";
        if (startsWith(0xff, 0xd8, 0xff)) return "image/jpeg";
        if (startsWithAscii("GIF87a") || startsWithAscii("GIF89a")) return "image/gif";
        if (startsWithAscii("RIFF") && bytes.length >= 12 &&
            bytes[8] === 0x57 && bytes[9] === 0x45 && bytes[10] === 0x42 && bytes[11] === 0x50) {
            return "image/webp";
        }
        if (startsWith(0x42, 0x4d)) return "image/bmp";
        if (startsWith(0x00, 0x00, 0x01, 0x00)) return "image/x-icon";
        // AVIF / HEIF：ftyp 盒
        if (bytes.length >= 12 &&
            bytes[4] === 0x66 && bytes[5] === 0x74 && bytes[6] === 0x79 && bytes[7] === 0x70) {
            const brand = String.fromCharCode(...bytes.slice(8, 12));
            if (brand === "avif" || brand === "avis") return "image/avif";
            if (brand === "heic" || brand === "heix" || brand === "mif1") return "image/heic";
        }

        // 音频
        if (startsWithAscii("ID3")) return "audio/mpeg";
        if (startsWith(0xff, 0xfb) || startsWith(0xff, 0xf3) || startsWith(0xff, 0xf2)) return "audio/mpeg";
        if (startsWithAscii("OggS")) return "audio/ogg";
        if (startsWithAscii("fLaC")) return "audio/flac";
        if (startsWithAscii("RIFF") && bytes.length >= 12 &&
            bytes[8] === 0x57 && bytes[9] === 0x41 && bytes[10] === 0x56 && bytes[11] === 0x45) {
            return "audio/wav";
        }
        // M4A / MP4 容器
        if (bytes.length >= 12 &&
            bytes[4] === 0x66 && bytes[5] === 0x74 && bytes[6] === 0x79 && bytes[7] === 0x70) {
            const brand = String.fromCharCode(...bytes.slice(8, 12));
            if (brand.indexOf("M4A") === 0 || brand === "mp42" || brand === "isom") return "audio/mp4";
        }

        // 兜底：交给浏览器自行判断
        return "";
    }
    /* eslint-enable no-magic-numbers, lines-around-comment, padding-line-between-statements */
}