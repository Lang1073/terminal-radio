// 网易云接口命令行封装：node tools/ncm.js <命令> [参数]
// 输出统一为一行 JSON，方便 Python 解析
const fs = require('fs');
const path = require('path');
const ncm = require('NeteaseCloudMusicApi');

const ROOT = path.resolve(__dirname, '..');
const COOKIE_FILE = path.join(ROOT, '.cookie');

function loadCookie() {
  try { return fs.readFileSync(COOKIE_FILE, 'utf8').trim(); } catch (e) { return ''; }
}
function saveCookie(c) {
  if (c) fs.writeFileSync(COOKIE_FILE, c, 'utf8');
}
function cookieFromResponse(res) {
  // 从 set-cookie 里拼出 MUSIC_U 等关键字段
  try {
    const raw = res.cookie && res.cookie.length ? res.cookie : (res.headers && res.headers['set-cookie']);
    if (!raw) return '';
    const arr = Array.isArray(raw) ? raw : [raw];
    return arr.map(x => String(x).split(';')[0]).join('; ');
  } catch (e) { return ''; }
}

const out = (o) => { process.stdout.write(JSON.stringify(o) + '\n'); };

(async () => {
  const cmd = process.argv[2] || '';
  const a1 = process.argv[3] || '';
  const a2 = process.argv[4] || '';
  const a3 = process.argv[5] || '';
  const cookie = loadCookie();

  try {
    if (cmd === 'qrkey') {
      const r = await ncm.login_qr_key({ timestamp: Date.now() });
      out({ ok: true, key: r.body.data.unikey });

    } else if (cmd === 'qrcreate') {
      const r = await ncm.login_qr_create({ key: a1, qrimg: true, timestamp: Date.now() });
      const d = r.body.data || {};
      const m = /^data:image\/png;base64,(.*)$/.exec(d.qrimg || '');
      let file = '';
      if (m) {
        file = path.join(ROOT, 'out', 'qr.png');
        fs.mkdirSync(path.dirname(file), { recursive: true });
        fs.writeFileSync(file, Buffer.from(m[1], 'base64'));
      }
      out({ ok: true, file, url: d.qrurl || '' });

    } else if (cmd === 'qrcheck') {
      let r = await ncm.login_qr_check({ key: a1, noCookie: true, timestamp: Date.now() });
      let code = Number((r.body || {}).code || r.code);
      let ck = cookieFromResponse(r);
      if (code === 803 && !ck) {
        r = await ncm.login_qr_check({ key: a1, timestamp: Date.now() });
        code = Number((r.body || {}).code || r.code);
        ck = cookieFromResponse(r);
      }
      if (code === 803 && ck) saveCookie(ck);
      out({ ok: true, code, hasCookie: !!ck, msg: (r.body || {}).message || '' });

    } else if (cmd === 'status') {
      if (!cookie) { out({ ok: true, loggedIn: false }); return; }
      const r = await ncm.login_status({ cookie, timestamp: Date.now() });
      const d = r.body.data || {};
      out({
        ok: true,
        loggedIn: !!d.profile,
        nickname: d.profile ? d.profile.nickname : '',
        userId: d.profile ? d.profile.userId : 0,
        vipType: d.profile ? d.profile.vipType : 0,
      });

    } else if (cmd === 'playlists') {
      const r = await ncm.user_playlist({ uid: a1, cookie, limit: 100, timestamp: Date.now() });
      const list = (r.body.playlist || []).map(p => ({
        id: p.id, name: p.name, count: p.trackCount, cover: p.coverImgUrl,
      }));
      out({ ok: true, playlists: list });

    } else if (cmd === 'tracks') {
      const r = await ncm.playlist_track_all({ id: a1, limit: 1000, offset: 0, cookie, timestamp: Date.now() });
      const songs = (r.body.songs || []).map(s => ({
        id: s.id, name: s.name,
        artist: (s.ar || s.artists || []).map(x => x.name).join(', '),
        artistIds: (s.ar || s.artists || []).map(x => x.id),
        artistNames: (s.ar || s.artists || []).map(x => x.name),
        album: (s.al || s.album || {}).name || '',
        albumId: ((s.al || s.album || {}).id) || 0,
        cover: (s.al || {}).picUrl || '',
        dur: Math.round((s.dt || s.duration || 0) / 1000),
      }));
      out({ ok: true, songs });

    } else if (cmd === 'url') {
      // v1 接口经常被风控 -460，改用旧的 song_url + br
      const brs = [320000, 192000, 128000];
      for (const br of brs) {
        let r;
        try { r = await ncm.song_url({ id: a1, br, cookie, timestamp: Date.now() }); }
        catch (e) { continue; }
        const d = (r.body && r.body.data && r.body.data[0]) || {};
        if (d.url && !d.freeTrialInfo) {
          out({ ok: true, url: d.url, br: d.br || br, size: d.size || 0 });
          return;
        }
        if (d.url && d.freeTrialInfo) {
          out({ ok: false, trial: true, msg: '这是试听片段，需要会员' });
          return;
        }
      }
      out({ ok: false, msg: '拿不到播放地址（可能需要会员）' });

    } else if (cmd === 'album') {
      const r = await ncm.album({ id: a1, cookie, timestamp: Date.now() });
      const b = r.body || {};
      const songs = (b.songs || []).map(s => ({
        id: s.id, name: s.name,
        artist: (s.ar || []).map(a => a.name).join(', '),
        artistIds: (s.ar || []).map(a => a.id),
        artistNames: (s.ar || []).map(a => a.name),
        album: (s.al || {}).name || '', albumId: ((s.al || {}).id) || 0, cover: (s.al || {}).picUrl || '',
        dur: Math.round((s.dt || 0) / 1000),
      }));
      const al = b.album || {};
      out({ ok: true, songs, album: {
        id: al.id, name: al.name || '', cover: al.picUrl || '',
        artist: (al.artist || {}).name || '', artists: (al.artists || []).map(x => x.name),
        publishTime: al.publishTime || 0, size: al.size || songs.length,
        desc: al.description || '',
      } });

    } else if (cmd === 'search') {
      const r = await ncm.cloudsearch({
        keywords: a1, limit: a2 || 30, offset: a3 || 0, cookie, timestamp: Date.now(),
      });
      const res = (r.body.result || {});
      const list = (res.songs || []).map(s => ({
        id: s.id, name: s.name,
        artist: (s.ar || []).map(a => a.name).join(', '),
        artistIds: (s.ar || []).map(a => a.id),
        artistNames: (s.ar || []).map(a => a.name),
        album: (s.al || {}).name || '', albumId: ((s.al || {}).id) || 0, cover: (s.al || {}).picUrl || '',
        dur: Math.round((s.dt || 0) / 1000),
      }));
      // 同时查一下同名歌手（单独一次请求），最多取 3 个
      let artists = [];
      try {
        const ar = await ncm.cloudsearch({
          keywords: a1, type: 100, limit: 3, cookie, timestamp: Date.now(),
        });
        artists = ((ar.body.result || {}).artists || []).slice(0, 3).map(x => ({
          id: x.id, name: x.name,
          cover: (x.img1v1Url || x.picUrl || ''),
          albumSize: x.albumSize || 0, songSize: x.musicSize || 0,
        }));
      } catch (e) { /* 查不到歌手不影响歌曲搜索 */ }
      out({ ok: true, songs: list, total: res.songCount || list.length,
            artists, artist: artists[0] || null });

    } else if (cmd === 'artist_songs') {
      const r = await ncm.artist_songs({
        id: a1, limit: a2 || 100, order: 'hot', cookie, timestamp: Date.now(),
      });
      const list = (r.body.songs || []).map(s => ({
        id: s.id, name: s.name,
        artist: (s.ar || []).map(a => a.name).join(', '),
        artistIds: (s.ar || []).map(a => a.id),
        artistNames: (s.ar || []).map(a => a.name),
        album: (s.al || {}).name || '', albumId: ((s.al || {}).id) || 0, cover: (s.al || {}).picUrl || '',
        dur: Math.round((s.dt || 0) / 1000),
      }));
      out({ ok: true, songs: list, total: list.length });

    } else if (cmd === 'daily') {
      const r = await ncm.recommend_songs({ cookie, timestamp: Date.now() });
      const d = (r.body.data || {});
      const list = (d.dailySongs || d.recommend || []).map(s => ({
        id: s.id, name: s.name, artist: (s.ar || []).map(a => a.name).join(', '),
        artistIds: (s.ar || []).map(a => a.id),
        artistNames: (s.ar || []).map(a => a.name),
        album: (s.al || {}).name || '', albumId: ((s.al || {}).id) || 0, cover: (s.al || {}).picUrl || '',
        dur: Math.round((s.dt || 0) / 1000),
      }));
      out({ ok: true, reason: d.recommendReasons ? 'personalized' : '', songs: list });

    } else if (cmd === 'radar') {
      // 每日推荐歌单（雷达）
      const r = await ncm.recommend_resource({ cookie, timestamp: Date.now() });
      const list = (r.body.recommend || []).map(p => ({
        id: p.id, name: p.name, cover: p.picUrl || '',
        count: p.playcount || 0, kind: 'radar',
      }));
      out({ ok: true, list });

    } else if (cmd === 'heart') {
      const r = await ncm.playmode_intelligence_list({
        id: a1, pid: a2, count: a3 || 50, cookie, timestamp: Date.now(),
      });
      // 返回结构是以序号为键的对象，不是数组
      const raw = (r.body.data || {});
      const list = Object.keys(raw)
        .filter(k => /^\d+$/.test(k))
        .sort((a, b) => Number(a) - Number(b))
        .map(k => raw[k])
        .map(w => (w && w.songInfo) ? Object.assign({}, w.songInfo, { id: w.id }) : w)
        .filter(s => s && s.id && s.name)
        .map(s => ({
          id: s.id, name: s.name, artist: (s.ar || []).map(a => a.name).join(', '),
        artistIds: (s.ar || []).map(a => a.id),
        artistNames: (s.ar || []).map(a => a.name),
          album: (s.al || {}).name || '', albumId: ((s.al || {}).id) || 0, cover: (s.al || {}).picUrl || '',
          dur: Math.round((s.dt || 0) / 1000),
        }));
      out({ ok: true, songs: list, count: list.length });

    } else if (cmd === 'like') {
      // a1=歌曲ID a2=1 收藏 / 0 取消
      const r = await ncm.like({
        id: a1, like: String(a2) === '1' ? 'true' : 'false', cookie, timestamp: Date.now(),
      });
      out({ ok: Number(r.body.code) === 200, code: r.body.code });

    } else if (cmd === 'likelist') {
      const r = await ncm.likelist({ uid: a1, cookie, timestamp: Date.now() });
      out({ ok: true, ids: r.body.ids || [] });

    } else if (cmd === 'lyric') {
      // lyric_new 带逐字（yrc），老接口只有整句；两个都试一遍
      let lrc = '', tlyric = '', yrc = '';
      try {
        const r = await ncm.lyric_new({ id: a1, cookie, timestamp: Date.now() });
        const b = r.body || {};
        lrc = (b.lrc && b.lrc.lyric) || '';
        tlyric = (b.tlyric && b.tlyric.lyric) || '';
        yrc = (b.yrc && b.yrc.lyric) || '';
      } catch (e) { /* 退到老接口 */ }
      if (!lrc) {
        try {
          const r = await ncm.lyric({ id: a1, cookie, timestamp: Date.now() });
          const b = r.body || {};
          lrc = (b.lrc && b.lrc.lyric) || '';
          tlyric = (b.tlyric && b.tlyric.lyric) || '';
        } catch (e) { /* 忽略 */ }
      }
      out({ ok: !!(lrc || yrc), lrc, tlyric, yrc });

    } else {
      out({ ok: false, msg: '未知命令: ' + cmd });
    }
  } catch (e) {
    const body = e && e.body;
    const code = body && body.code;
    const msg = (body && body.message) || (e && e.message) || String(e);
    out({ ok: false, code: code || 0, msg: String(msg).slice(0, 200) });
  }
})();
