# Worker protocol

Every ID except numeric project and PR is a string. JSON unless specified. Times are integer Unix seconds. Error envelope is unchanged.

## Worker

Use Bearer token on every request. The control plane derives worker ID and project from operator config. Prefix /internal/v1. POST body always JSON. No registration secret or host environment may enter a container.

- POST /register and /heartbeat with {capabilities:string[], ready:boolean, reason:string, free_mb:integer}. Return {mode:"active"|"paused"|"draining"}. Limit reason to a fixed safe code.
- POST /claim {} returns 204 or {attempt_id,job_id,run_id,project_id:int,sha,source_digest,pipeline_digest,job:{id,name,image,steps:[{name,run,cwd}],env:Record<string,string>,artifacts:string[],junit:string[],outputs:Record<string,"string"|"integer"|"boolean">,cpu:float,memory_mb:int,timeout:int,storage_mb:int,capabilities:string[]}}. Image is full OCI name@sha256:digest. cwd relative or ".". Artifact paths literal relative paths. All jobs use immutable source. No commands from browser.
- GET /attempts/{attempt_id}/source returns uncompressed tar (max 128 MiB, regular files only). Require SHA256 equals source_digest. Stage privately. Never unpack untrusted paths on host.
- POST /attempts/{attempt_id}/heartbeat {} every 10 seconds during all phases. Returns {cancel:boolean}. Fail closed on loss or rejection. POST /attempts/{attempt_id}/start {} before execution. Return {ok:true}.
- POST /attempts/{attempt_id}/logs {seq:int,step:string,text:string} starting at 1, complete lines only, max 8192 bytes per request text. Returns {ok:true}. Truncate oversized lines safely.
- POST /attempts/{attempt_id}/artifacts {path:string,data:string} base64 (max 4 MiB decoded per file). Returns {ok:true}. Upload declared artifacts and JUnit before result. Never upload symlinks.
- POST /attempts/{attempt_id}/finish {status:"succeeded"|"failed"|"timed_out"|"infrastructure_error"|"canceled",outputs:object,steps:[{name:string,status:"succeeded"|"failed"|"timed_out"|"canceled"|"infrastructure_error",exit_code:int|null}]}. Returns {ok:true}. Successful step list must match job. Typed outputs from forge-outputs.json when configured. A canceled lease returns 409 on writes. 409 is terminal.

## GitHub Actions runners

Uses the same worker token. Shared workers have no project. The main one is configured in FORGE_CI_ACTIONS, extra ones are rows in `remote_workers`.

- POST /runners/poll with the register body. Returns {mode,runner:null|{id,project:int,timeout:int,config:string}}. config is a one-use GitHub secret. Never log or store it.
- POST /runners/{id}/heartbeat {} returns {cancel:boolean}. POST /runners/{id}/finish {status}.
- POST /runners/usage {caches:[{project:int,size:int}]|null,runners:[{id,received:int,sent:int}]} returns {ok:true}. Sizes are bytes. caches lists every cache on the worker, so a missing repository has none. null means not measured. runners holds the network use of finished jobs, and sending one again replaces it. The API ignores repositories it does not serve and runners of other workers. This is a separate request because an older API refuses fields it does not know. A worker that gets an error keeps working and tries again in ten minutes.

## Dashboard

Use existing /api/v1/session and /api/v1/projects. Session CSRF + Origin and Idempotency-Key on mutations. Paths below relative to /api/v1. Query project_id on worker endpoints. GET responses:

- /projects/{project_id}/runs returns Run[], /runs/{id} returns Run. Run={id,project_id:number,number:number,sha,pipeline,pipeline_digest,status,created:number,jobs:Job[]}. Job={id,name,status,needs:string[],attempts:Attempt[]}. Attempt={id,status,worker,started:number,steps:[{name,status,exit_code:number|null}]}. State strings pending,blocked,queued,leased,running,succeeded,failed,timed_out,canceled,skipped,infrastructure_error. needs uses display names.
- /projects/{project_id}/actions returns the runs of the newest 100 jobs, or with ?run=ID one run, always with every job: {enabled:boolean,runs_on:string[],failure:string|null,jobs:[{id,workflow,name,branch,sha,url,status,conclusion,runnable:boolean,created,started,completed,pull,worker}]}. pull is the pull request number and worker the server, or null.
- /activity returns recent jobs of every active repository the caller can open: {now:number,enabled:boolean,projects:[{id,name}],summary:{running,queued,failed_24h},workers:[…as in /workers, plus busy:boolean],jobs:[…as above, plus project_id and project_name]}. A key sees only its own repository. busy does not say for which repository.
- /projects/{project_id}/pipelines returns [{id,name,digest}]. POST /projects/{project_id}/runs {number:int,sha:string,pipeline:string,pipeline_digest:string} selects current open PR head and trusted definition. Returns Run. Maintainer/admin. No forks. Blocked approval admin only via POST /runs/{id}/approve {sha,pipeline_digest}.
- POST /runs/{id}/cancel or /retry {} returns Run. Maintainer/admin. Retry creates new run.
- /jobs/{id}/logs?attempt_id=...&after=0 returns [{seq:number,step,text,created:number}]. SSE /jobs/{id}/logs/stream?attempt_id=...&after=0 uses id: seq and data: JSON log row, event: end on completion. 
- /runs/{id}/artifacts returns [{id,attempt_id,path,size:number,sha256,junit:{tests:number,failures:number}|null}]. /artifacts/{id}/download is attachment.
- /workers?project_id=N returns [{id,mode,ready:boolean,reason,last_seen:number,online:boolean,capabilities:string[],free_mb:number,remote:boolean}]. POST /workers/{id}/{pause|drain|resume}?project_id=N {} admin only returns {ok:true}. /storage?project_id=N returns {logs:number,artifacts:number,cache:number|null,unmeasured:number,network:{received:number,sent:number,since:number}|null} in bytes. logs and artifacts belong to native pipelines. cache adds up all configured workers, and null means that none has measured yet. unmeasured counts the workers that have not. network covers jobs started in the last 30 days, and since is the start of the first one that was measured.
