# The speech model runs in worker processes, never in the server's process

mlx-whisper keeps one model per process (a process-wide singleton) and runs its decode loop in Python, holding the GIL. Run on threads of the server, K workers would share one model and stall the dashboard's requests and live updates while they decode, and a Metal crash or out-of-memory would take the server down. So each transcription worker is a spawned process of its own (`ProcessWorker`): it creates its Transcriber, loading the model (about 3 GB), on its first file and keeps it for later ones. The server's process only waits on a pipe.

The workers are our own processes rather than a `ProcessPoolExecutor`: a crashed worker is replaced without breaking the others, changing the number of workers stops exactly the surplus ones once they are idle, and stopping the tool terminates a worker in the middle of a long transcription instead of waiting for it.

## Consequences

The Transcriber factory must be importable by name (spawned, not forked, processes), and segments cross the pipe as plain tuples. Tests use `InProcessWorker`, which runs a fake Transcriber on the calling thread; `ProcessWorker` itself is tested with a small spawnable fake. Downloads stay on threads of the server's process: yt-dlp mostly waits on the network and hands merging to ffmpeg.
