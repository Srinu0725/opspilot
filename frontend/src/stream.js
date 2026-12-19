// Parse the POST-based SSE protocol incrementally, including split UTF-8 characters.
export async function readChatEvents(response, onEvent) {
  if (!response.body || !response.headers.get("content-type")?.includes("text/event-stream")) {
    throw new Error("The backend did not return an event stream.");
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "", started = false, provider = false, hasText = false;
  try {
    while (true) {
      const { value, done } = await reader.read();
      buffer += done ? decoder.decode() : decoder.decode(value, { stream: true });
      if (buffer.length > 1_000_000) throw new Error("Assistant stream event is too large.");
      let delimiter;
      while ((delimiter = /\r?\n\r?\n/.exec(buffer))) {
        const frame = buffer.slice(0, delimiter.index);
        buffer = buffer.slice(delimiter.index + delimiter[0].length);
        let event = "message";
        const data = [];
        for (const line of frame.split(/\r?\n/)) {
          if (line.startsWith("event:")) event = line.slice(6).trim();
          if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""));
        }
        if (!data.length) continue; // comments/keepalives
        let payload;
        try { payload = JSON.parse(data.join("\n")); }
        catch { throw new Error("The assistant returned a malformed stream event."); }
        if (event === "error") {
          const error = new Error(typeof payload?.message === "string" ? payload.message : "The assistant stream failed.");
          error.code = payload?.code;
          throw error;
        }
        if (event === "start" && !started) started = true;
        else if (event === "provider" && started && !provider && typeof payload?.provider === "string") provider = true;
        else if (event === "delta" && provider && typeof payload?.text === "string") hasText ||= !!payload.text;
        else if (event === "done" && provider && hasText) return payload;
        else throw new Error("Unexpected assistant stream event.");
        onEvent?.(event, payload);
      }
      if (done) throw new Error("The assistant stream ended before completion.");
    }
  } finally {
    // Cancel the body on completion, failure or caller abort to release the connection.
    try { await reader.cancel(); } catch { /* stream already closed */ }
    reader.releaseLock();
  }
}
