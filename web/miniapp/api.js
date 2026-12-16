/* 微信小程序对接示例：考试异常行为检测后端接口 */
/* 把 BASE 换成你的 HTTPS 域名；正式环境不要用演示 Token。 */

const BASE = 'https://your-domain.com';
const TOKEN = wx.getStorageSync('examToken') || 'exam-demo-token';

function request(path, method, data) {
  return new Promise((resolve, reject) => {
    wx.request({
      url: BASE + path,
      method: method || 'GET',
      data: data || {},
      header: {
        'Content-Type': 'application/json',
        'X-Exam-Token': TOKEN
      },
      success(res) {
        if (res.statusCode >= 200 && res.statusCode < 300) resolve(res.data);
        else reject(res.data || { error: res.statusCode });
      },
      fail: reject
    });
  });
}

function createSession(examId, candidateId) {
  return request('/api/sessions', 'POST', {
    exam_id: examId,
    candidate_id: candidateId,
    mode: 'hybrid',
    meta: { platform: 'miniprogram' }
  });
}

function saveConsent(sessionId, cameraGranted) {
  return request(`/api/sessions/${sessionId}/consent`, 'POST', {
    camera: !!cameraGranted,
    microphone: false,
    storage: true,
    note: 'miniprogram user consent'
  });
}

function getEvents(sessionId) {
  return request(`/api/sessions/${sessionId}/events`, 'GET');
}

/* 录像文件上传：filePath 来自 wx.chooseMedia 或 wx.getRecorderManager */
function uploadVideo(sessionId, filePath) {
  return new Promise((resolve, reject) => {
    wx.uploadFile({
      url: `${BASE}/api/videos?session_id=${sessionId}&token=${TOKEN}`,
      filePath: filePath,
      name: 'file',
      header: { 'X-Exam-Token': TOKEN },
      success(res) {
        try { resolve(JSON.parse(res.data)); }
        catch (e) { reject({ error: 'bad upload response', raw: res.data }); }
      },
      fail: reject
    });
  });
}

function startAnalysis(sessionId, videoId, autoUpload) {
  return request('/api/analyze', 'POST', {
    session_id: sessionId,
    video_id: videoId,
    auto_upload: !!autoUpload
  });
}

function pollTask(taskId, onUpdate) {
  const timer = setInterval(() => {
    request(`/api/tasks/${taskId}`, 'GET').then(task => {
      if (onUpdate) onUpdate(task);
      if (task.status === 'done' || task.status === 'failed') clearInterval(timer);
    }).catch(err => {
      clearInterval(timer);
      if (onUpdate) onUpdate({ status: 'failed', detail: String(err) });
    });
  }, 1500);
  return () => clearInterval(timer);
}

/* 实时检测：把 camera frame 的 RGBA ArrayBuffer 推给后端 */
function connectMonitor(sessionId, onResult) {
  const url = `wss://${BASE.replace(/^https?:\/\//, '')}/ws/monitor/${sessionId}?token=${TOKEN}`;
  const socket = wx.connectSocket({ url });

  socket.onMessage(res => {
    try {
      const msg = JSON.parse(res.data);
      if (msg.type === 'frame_result' && onResult) onResult(msg);
    } catch (e) { /* ignore */ }
  });

  return {
    ready: () => socket.readyState === 1,
    sendFrame(frame) {
      if (socket.readyState !== 1) return;
      socket.send({
        data: JSON.stringify({
          type: 'frame',
          ts: Date.now(),
          format: 'rgba',
          width: frame.width,
          height: frame.height,
          image: wx.arrayBufferToBase64(frame.data)
        })
      });
    },
    close() { socket.close(); }
  };
}

module.exports = {
  createSession,
  saveConsent,
  getEvents,
  uploadVideo,
  startAnalysis,
  pollTask,
  connectMonitor
};
