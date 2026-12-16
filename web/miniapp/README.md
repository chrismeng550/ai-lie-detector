# 微信小程序对接示例

## 1. 页面组件

```xml
<camera device-position="front" flash="off" binderror="onCameraError"
        style="width:100%;height:300px"></camera>
<button bindtap="startMonitor">授权并开始监控</button>
<button bindtap="stopMonitor">停止监控</button>
<input placeholder="考生编号" value="{{candidateId}}" bindinput="onCandidateInput"/>
<button bindtap="chooseVideo">选择录像上传分析</button>
<view>风险：{{risk}}</view>
<view wx:for="{{events}}" wx:key="index">{{item.label}} · {{item.detail}}</view>
```

需要在 `app.json` 里声明相机权限：

```json
{
  "permission": {
    "scope.camera": {
      "desc": "用于考试期间的异常行为风险提示"
    }
  }
}
```

## 2. 页面逻辑示例

```js
const api = require('./api.js');

Page({
  data: {
    candidateId: 'S001',
    sid: '',
    risk: 0,
    events: []
  },

  async onLoad() {
    const s = await api.createSession('EXAM-2026-001', this.data.candidateId);
    this.setData({ sid: s.session_id });

    // 小程序 camera 组件帧回调，拿到的是 RGBA ArrayBuffer
    this.listener = wx.createCameraContext().onCameraFrame(frame => {
      if (this.socket && this.socket.ready()) this.socket.sendFrame(frame);
    });
    this.listener.start();
  },

  async startMonitor() {
    const granted = await new Promise(resolve => {
      wx.authorize({
        scope: 'scope.camera',
        success: () => resolve(true),
        fail: () => resolve(false)
      });
    });
    if (!granted) {
      wx.showToast({ icon: 'none', title: '需要相机授权' });
      return;
    }
    await api.saveConsent(this.data.sid, true);
    this.socket = api.connectMonitor(this.data.sid, msg => {
      this.setData({ risk: Math.round(msg.risk) });
      msg.events.forEach(e => {
        this.setData({ events: [{ label: e.label, detail: e.detail }].concat(this.data.events) });
      });
    });
  },

  stopMonitor() {
    if (this.socket) this.socket.close();
    this.socket = null;
  },

  chooseVideo() {
    wx.chooseMedia({
      count: 1,
      mediaType: ['video'],
      success: async res => {
        const file = res.tempFiles[0];
        const up = await api.uploadVideo(this.data.sid, file.tempFilePath);
        const task = await api.startAnalysis(this.data.sid, up.video_id, false);
        wx.showLoading({ title: '分析中' });
        api.pollTask(task.task_id, t => {
          if (t.status === 'done') {
            wx.hideLoading();
            wx.showModal({
              title: '分析完成',
              content: `风险 ${t.result.overall}（${t.result.level}），事件 ${t.result.event_count} 条`,
              confirmText: '打开报告',
              success: r => {
                if (r.confirm) {
                  wx.navigateTo({ url: '/pages/webview/index?url=' + encodeURIComponent(t.result.report_url) });
                }
              }
            });
          }
        });
      }
    });
  },

  onUnload() {
    if (this.listener) this.listener.stop();
    if (this.socket) this.socket.close();
  }
});
```

## 3. 注意事项

- 小程序要求 `wss://` 和 HTTPS 域名，且域名要在小程序后台配置为合法域名。
- `onCameraFrame` 的帧数据是 RGBA，直接 base64 传给后端，后端用 `format:"rgba"` 解码。
- 实时采帧建议 5–10 fps，别在小程序端做重计算。
- `consent` 接口只是服务端留痕，真正的授权必须通过 `wx.authorize` / 用户主动点击完成。
- 输出是风险线索，不能自动判定作弊或自动处分。
