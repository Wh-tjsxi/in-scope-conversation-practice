"""
load_sampler.py - once a second, how busy each part of the container is. Started by modal_vllm.py only when
SCENE_SAMPLE_LOAD=1 at deploy time. Prints one line per busy second, starting with LOADSAMPLE, to the app's logs:

    {"t": seconds since start, "cpu": {"api": %, "vllm-front": %, "engine": %, "other": %}, "gpu": %, "cores": n}

100% = one CPU core fully busy. Answers: at full load, is the limit the GPU or a Python process?
"""

import json
import subprocess
import time
import urllib.request

import psutil      # installed with vLLM


def group_of(process: psutil.Process) -> str:
    try:
        line = " ".join(process.cmdline())
        name = process.name()
    except psutil.Error:
        return "other"
    if "uvicorn" in line:
        return "api"
    if "EngineCore" in name or "EngineCore" in line:
        return "engine"
    if "vllm" in line:
        return "vllm-front"
    return "other"


GPU_FIELDS = ("name", "utilization.gpu", "utilization.memory", "power.draw", "power.limit", "clocks.sm", "clocks.max.sm")
REASON_FIELDS = ("clocks_event_reasons.active", "clocks_throttle_reasons.active")    # renamed in newer drivers
COUNTERS = ("vllm:iteration_tokens_total_sum", "vllm:iteration_tokens_total_count", "vllm:prompt_tokens_total",
            "vllm:generation_tokens_total")
GAUGES = ("vllm:num_requests_running", "vllm:num_requests_waiting", "vllm:kv_cache_usage_perc")


def gpu_state() -> dict:
    """nvidia-smi's view: busy %, memory-controller busy %, watts, clocks, and why the clock is held down (a bitmask)."""
    state = _query(GPU_FIELDS)
    for field in REASON_FIELDS:
        reason = _query((field,))
        if reason.get(field) is not None:
            state["clock_reasons"] = reason[field]
            break
    return state


def _query(fields: tuple[str, ...]) -> dict:
    try:
        answer = subprocess.run(["nvidia-smi", f"--query-gpu={','.join(fields)}", "--format=csv,noheader,nounits"],
                                capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return {}
    if answer.returncode != 0:
        return {}
    state = {}
    for name, value in zip(fields, answer.stdout.strip().split(",")):
        value = value.strip()
        try:
            state[name] = int(value, 16) if value.startswith("0x") else float(value)
        except ValueError:
            state[name] = value or None          # text fields such as the GPU's name
    return state


def vllm_metrics() -> dict:
    """vLLM's own Prometheus counters (localhost only), summed over labels."""
    try:
        with urllib.request.urlopen("http://127.0.0.1:8000/metrics", timeout=2) as answer:
            text = answer.read().decode()
    except OSError:
        return {}
    found = {}
    for line in text.splitlines():
        if line.startswith("#"):
            continue
        name = line.split("{", 1)[0].split(" ", 1)[0]
        if name in COUNTERS or name in GAUGES:
            found[name] = found.get(name, 0.0) + float(line.rsplit(" ", 1)[1])
    return found


def main() -> None:
    started = time.monotonic()
    seen: dict[int, psutil.Process] = {}
    last_metrics: dict = {}
    while True:
        for process in psutil.process_iter():
            if process.pid not in seen:
                seen[process.pid] = process
                try:
                    process.cpu_percent(None)      # the first reading only sets the starting point
                except psutil.Error:
                    pass
        time.sleep(1)
        cpu = {"api": 0.0, "vllm-front": 0.0, "engine": 0.0, "other": 0.0}
        for pid, process in list(seen.items()):
            try:
                cpu[group_of(process)] += process.cpu_percent(None)
            except psutil.Error:
                del seen[pid]
        state = gpu_state()
        now_metrics = vllm_metrics()
        moved = {name: now_metrics.get(name, 0.0) - last_metrics.get(name, 0.0) for name in COUNTERS}
        last_metrics = now_metrics
        gpu = state.get("utilization.gpu")
        if cpu["api"] > 5 or (gpu or 0) > 5:
            steps = moved["vllm:iteration_tokens_total_count"]
            sample = {"t": round(time.monotonic() - started), "cpu": {k: round(v) for k, v in cpu.items()},
                      "gpu": gpu, "cores": psutil.cpu_count(), "nvsmi": state,
                      "steps": steps, "tokens_per_step": round(moved["vllm:iteration_tokens_total_sum"] / steps, 1)
                      if steps else None,
                      "prompt_tokens": moved["vllm:prompt_tokens_total"],
                      "generated_tokens": moved["vllm:generation_tokens_total"],
                      "gauges": {name: now_metrics.get(name) for name in GAUGES}}
            print("LOADSAMPLE " + json.dumps(sample), flush=True)


if __name__ == "__main__":
    main()
