import test from 'node:test';
import assert from 'node:assert/strict';
import { buildDefaultWhepUrl, resolveWhepUrl, PlayerState } from '../../src/real_time_cam/presentation/web/js/constants.js';
import { nextRotationDeg, computeRotationScale } from '../../src/real_time_cam/presentation/web/js/rotation.js';
import { WhepPlayerClient, applyZeroLatencyReceiverHints, describeHttpFailureFa } from '../../src/real_time_cam/presentation/web/js/whep-client.js';

test('WHEP and IPv6 addresses resolve without a hardcoded host', () => {
  const page = {hostname:'192.168.1.2', protocol:'http:', search:''};
  assert.equal(buildDefaultWhepUrl(page), 'http://192.168.1.2:8889/cam/whep');
  assert.equal(resolveWhepUrl(page, {public_host:'2001:db8::1', webrtc_http_port:9990, whep_path:'/drone/whep'}), 'http://[2001:db8::1]:9990/drone/whep');
  assert.equal(buildDefaultWhepUrl({...page, search:'?whep=https%3A%2F%2Fother%2Fpath'}), 'https://other/path');
});

test('rotation fit and optional low-latency receiver hints', () => {
  assert.equal(nextRotationDeg(0),90);
  assert.equal(nextRotationDeg(270),0);
  assert.equal(computeRotationScale({stageWidthPx:1600, stageHeightPx:900, videoWidthPx:1600, videoHeightPx:900, rotationDeg:90}), .5625);
  const receiver={playoutDelayHint:2,jitterBufferTarget:2};
  const track={contentHint:'detail'};
  applyZeroLatencyReceiverHints(receiver,track);
  assert.equal(receiver.playoutDelayHint,0);
  assert.equal(receiver.jitterBufferTarget,0);
  assert.equal(track.contentHint,'motion');
  assert.match(describeHttpFailureFa(404),/سرور رسانه/);
});

class FakePeer extends EventTarget {
  constructor() { super(); this.iceGatheringState='complete'; this.connectionState='new'; this.localDescription=null; this.closed=false; }
  addTransceiver() { return {receiver:{}}; }
  async createOffer() { return {type:'offer',sdp:'test offer'}; }
  async setLocalDescription(offer) { this.localDescription=offer; }
  async setRemoteDescription(answer) { this.answer=answer; }
  getReceivers() { return []; }
  close() { this.closed=true; }
}

test('WHEP connects, emits state and deletes its resource', async (t) => {
  const oldPc=globalThis.RTCPeerConnection, oldFetch=globalThis.fetch;
  t.after(()=>{globalThis.RTCPeerConnection=oldPc;globalThis.fetch=oldFetch;});
  globalThis.RTCPeerConnection=FakePeer;
  const calls=[];
  globalThis.fetch=async (url,opts)=>{
    calls.push([url,opts.method]);
    if(opts.method==='POST') return new Response('answer',{status:201,headers:{Location:'/cam/whep/session/abc'}});
    return new Response(null,{status:204});
  };
  const states=[];
  const client=new WhepPlayerClient({onStateChange:(state)=>states.push(state),onMediaStream:()=>{}});
  assert.equal(await client.connect('http://relay.local:8889/cam/whep'),true);
  const peer=client._session.peer;
  peer.connectionState='connected';peer.dispatchEvent(new Event('connectionstatechange'));
  assert.deepEqual(states,[PlayerState.CONNECTING,PlayerState.LIVE]);
  await client.disconnect();
  assert.equal(peer.closed,true);
  assert.ok(calls.some(([url,method])=>method==='DELETE' && url==='http://relay.local:8889/cam/whep/session/abc'));
});

test('a delayed old handshake cannot replace or close the new session', async (t) => {
  const oldPc=globalThis.RTCPeerConnection, oldFetch=globalThis.fetch;
  t.after(()=>{globalThis.RTCPeerConnection=oldPc;globalThis.fetch=oldFetch;});
  globalThis.RTCPeerConnection=FakePeer;
  let resolveFirst;
  const deletes=[];let postCount=0;
  globalThis.fetch=(url,opts)=>{
    if(opts.method==='DELETE'){deletes.push(url);return Promise.resolve(new Response(null,{status:204}));}
    postCount++;
    if(postCount===1) return new Promise(resolve=>{resolveFirst=resolve;});
    return Promise.resolve(new Response('answer two',{status:201,headers:{Location:'/new'}}));
  };
  const client=new WhepPlayerClient({onStateChange:()=>{},onMediaStream:()=>{}});
  const first=client.connect('http://relay.local:8889/cam/whep');
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(typeof resolveFirst,'function');
  assert.equal(await client.connect('http://relay.local:8889/cam/whep'),true);
  const current=client._session.peer;
  resolveFirst(new Response('answer one',{status:201,headers:{Location:'/old'}}));
  assert.equal(await first,false);
  assert.equal(client._session.peer,current);
  assert.ok(deletes.includes('http://relay.local:8889/old'));
  await client.disconnect();
});
