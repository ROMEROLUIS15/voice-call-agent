"use strict";

// A client's call from a signed link: the token is read from the URL fragment, then one WebRTC
// peer connection to the agent is negotiated with a single offer and answer (no trickle ICE).

const LINK_PATH = "/call/link";
const OFFER_PATH = "/call/offer";
const TEXTS_PATH = "/call/page_texts.json";
const KEEP_ALIVE_INTERVAL_MS = 1000;
const ICE_GATHERING_LIMIT_MS = 3000;
const CAN_CALL = new Set(["ready", "ended", "mic_blocked", "busy", "failed"]);
const ON_A_CALL = new Set(["microphone", "connecting", "in_call"]);
const REFUSALS = { 429: "limit", 503: "busy" };

// Kept in memory only: it leaves the address bar as soon as it is read.
const token = window.location.hash.slice(1);
window.history.replaceState(null, "", window.location.pathname);

let texts = {};
let link = null;
let peer = null;
let microphone = null;
let keepAlive = null;
// Grows with every new call and hang-up: a step of an abandoned call stops there.
let attempt = 0;

function element(id) {
  return document.getElementById(id);
}

function show(state) {
  element("call-status").textContent = texts[state];
  element("start-call").disabled = !CAN_CALL.has(state);
  element("start-call").hidden = ON_A_CALL.has(state);
  element("hang-up").disabled = !ON_A_CALL.has(state);
  element("hang-up").hidden = !ON_A_CALL.has(state);
}

async function loadTexts() {
  const locale = navigator.language.toLowerCase().startsWith("en") ? "en" : "es";
  const response = await fetch(TEXTS_PATH);
  texts = (await response.json())[locale];
  document.documentElement.lang = locale;
  document.title = texts.title;
  element("start-call").textContent = texts.call;
  element("hang-up").textContent = texts.hang_up;
}

function post(path, body) {
  return fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

// The state a refused request leaves the page in.
async function refusalState(response) {
  if (response.status === 403) {
    const body = await response.json();
    return body.error === "expired" ? "expired" : "invalid";
  }
  return REFUSALS[response.status] || "failed";
}

async function checkLink() {
  if (token === "") {
    show("invalid");
    return;
  }
  show("checking");
  const response = await post(LINK_PATH, { token });
  if (!response.ok) {
    show(await refusalState(response));
    return;
  }
  link = await response.json();
  element("business-name").textContent = link.business_name;
  show("ready");
}

// A STUN server that does not answer must not hold the call: go on with what was gathered.
function iceGathered(connection) {
  return new Promise((resolve) => {
    if (connection.iceGatheringState === "complete") {
      resolve();
      return;
    }
    setTimeout(resolve, ICE_GATHERING_LIMIT_MS);
    connection.addEventListener("icegatheringstatechange", () => {
      if (connection.iceGatheringState === "complete") {
        resolve();
      }
    });
  });
}

// Pipecat's SmallWebRTC connection reads these pings to know the browser is still there, and
// says on the same channel when it hangs up.
function openChannel(connection) {
  const channel = connection.createDataChannel("keep-alive");
  channel.addEventListener("open", () => {
    keepAlive = setInterval(() => channel.send("ping"), KEEP_ALIVE_INTERVAL_MS);
  });
  channel.addEventListener("message", (event) => {
    if (connection === peer && event.data.includes('"peerLeft"')) {
      release("ended");
    }
  });
}

function connectTo(stream) {
  const connection = new RTCPeerConnection({ iceServers: link.ice_servers });
  connection.addTransceiver(stream.getAudioTracks()[0], {
    direction: "sendrecv",
    streams: [stream],
  });
  openChannel(connection);
  connection.addEventListener("track", (event) => {
    const voice = element("agent-voice");
    voice.srcObject = new MediaStream([event.track]);
    voice.play().catch(() => {}); // `autoplay` covers a browser that refuses here.
  });
  connection.addEventListener("connectionstatechange", () => {
    if (connection !== peer) {
      return;
    }
    if (connection.connectionState === "connected") {
      show("in_call");
    } else if (connection.connectionState === "failed") {
      release("failed");
    } else if (connection.connectionState === "closed") {
      release("ended");
    }
  });
  return connection;
}

async function startCall() {
  const current = ++attempt;
  // Asked for during the tap, which iOS Safari requires to play sound later.
  element("agent-voice").play().catch(() => {});
  show("microphone");
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
  } catch {
    if (current === attempt) {
      release("mic_blocked");
    }
    return;
  }
  if (current !== attempt) {
    stream.getTracks().forEach((track) => track.stop());
    return;
  }
  microphone = stream;
  peer = connectTo(stream);
  await negotiate(peer, current);
}

async function negotiate(connection, current) {
  show("connecting");
  await connection.setLocalDescription(await connection.createOffer());
  await iceGathered(connection);
  if (current !== attempt) {
    return;
  }
  const offer = connection.localDescription;
  const response = await post(OFFER_PATH, { token, sdp: offer.sdp, type: offer.type });
  if (current !== attempt) {
    return;
  }
  if (!response.ok) {
    release(await refusalState(response));
    return;
  }
  await connection.setRemoteDescription(await response.json());
}

// Close the call, if there is one, and leave the page in `state`.
function release(state) {
  attempt += 1;
  clearInterval(keepAlive);
  keepAlive = null;
  if (peer !== null) {
    const connection = peer;
    peer = null;
    connection.close();
  }
  if (microphone !== null) {
    microphone.getTracks().forEach((track) => track.stop());
    microphone = null;
  }
  show(state);
}

element("start-call").addEventListener("click", () => {
  if (link === null) {
    checkLink().catch(() => show("failed"));
    return;
  }
  startCall().catch(() => release("failed"));
});
element("hang-up").addEventListener("click", () => release("ended"));
// Another link opened in this tab changes only the fragment, which loads nothing by itself.
window.addEventListener("hashchange", () => window.location.reload());
window.addEventListener("pagehide", () => {
  if (peer !== null || microphone !== null) {
    release("ended");
  }
});
loadTexts()
  .then(checkLink)
  .catch(() => show("failed"));
