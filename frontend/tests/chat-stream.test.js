import test from "node:test";
import assert from "node:assert/strict";
import { readChatEvents } from "../src/stream.js";

const enc = new TextEncoder();
const frame = (event, payload) => "event: " + event + "\r\ndata: " + JSON.stringify(payload) + "\r\n\r\n";
const start = frame("start", {status:"waiting"});
const provider = frame("provider", {provider:"gemini",model:"test"});
const delta = text => frame("delta", {text});
const done = frame("done", {model:"test",first_token_ms:20,latency_ms:50});
function response(wire, step=3) {
  const bytes = enc.encode(wire);
  let pos = 0;
  return new Response(new ReadableStream({
    pull(controller) {
      if (pos >= bytes.length) return controller.close();
      controller.enqueue(bytes.slice(pos, pos+step));
      pos += step;
    }
  }), {headers:{"content-type":"text/event-stream"}});
}

test("split CRLF, JSON and multibyte Unicode across reads", async () => {
  const observed=[];
  const metadata=await readChatEvents(response(start+provider+delta("café ")+delta("🚀")+done,1), (event,payload)=>observed.push([event,payload]));
  assert.deepEqual(observed.map(x=>x[0]),["start","provider","delta","delta"]);
  assert.equal(observed[2][1].text+observed[3][1].text,"café 🚀");
  assert.equal(metadata.first_token_ms,20);
});

test("receive first delta before the terminal event exists", async () => {
  let streamController;
  const events=[];
  let first;
  const received = new Promise(resolve=>{first=resolve;});
  const result=readChatEvents(new Response(new ReadableStream({start(c){streamController=c;c.enqueue(enc.encode(start+provider+delta("first")));}}),{headers:{"content-type":"text/event-stream"}}),(event,payload)=>{events.push(event);if(event==="delta")first(payload.text);});
  assert.equal(await received,"first");
  assert.deepEqual(events,["start","provider","delta"]);
  streamController.enqueue(enc.encode(delta(" second")+done));
  streamController.close();
  assert.equal((await result).latency_ms,50);
});

test("EOF without done is an error; partial text stays observable",async()=>{
  const events=[];
  await assert.rejects(readChatEvents(response(start+provider+delta("partial")),(event,payload)=>{if(event==="delta")events.push(payload.text);}),/before completion/);
  assert.deepEqual(events,["partial"]);
});

test("terminal provider error preserves normalized code",async()=>{
  await assert.rejects(readChatEvents(response(start+provider+delta("partial")+frame("error",{code:"timeout",message:"Deadline exceeded"}))),{message:"Deadline exceeded",code:"timeout"});
});

test("unexpected ordering and malformed JSON are rejected",async()=>{
  await assert.rejects(readChatEvents(response(start+delta("out of order"))),/Unexpected/);
  await assert.rejects(readChatEvents(response(start+"event: provider\ndata: {bad}\n\n")),/malformed/);
});
