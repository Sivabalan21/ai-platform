/** Answers like Ollama, one word at a time. A prompt with "forever" never ends by itself. */
import { createServer } from "node:http";

let closedEarly = 0;
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

createServer(async (request, response) => {
  if (request.url === "/closed") return response.end(JSON.stringify({ closedEarly }));
  let body = "";
  for await (const chunk of request) body += chunk;
  const forever = body.includes("forever");
  let open = true;
  response.on("close", () => {
    open = false;
    if (!response.writableEnded) closedEarly += 1;
  });
  const line = (reply) => response.write(`${JSON.stringify({ model: "fake", ...reply })}\n`);
  for (let i = 1; open && (forever || i <= 10); i += 1) {
    line({ message: { role: "assistant", content: `word${i} ` }, done: false });
    await pause(150);
  }
  if (!open) return;
  const counts = { prompt_eval_count: 7, eval_count: 10 };
  line({ message: { role: "assistant", content: "<b>end</b>" }, done: false });
  line({ message: { role: "assistant", content: "" }, done: true, done_reason: "stop", ...counts });
  response.end();
}).listen(Number(process.env.PORT));
