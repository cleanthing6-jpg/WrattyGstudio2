"use client";
import { useState } from "react";
import { uploadStem } from "@/lib/freeUpload";

const PRESETS = [
  { id: "club", label: "Club" },
  { id: "radio", label: "Radio" },
  { id: "festival", label: "Festival" },
  { id: "reveal", label: "Reveal" },
  { id: "announcer", label: "Announcer" },
  { id: "robo", label: "Robo" },
  { id: "echo", label: "Echo" },
];

export default function DJDropCard() {
  const [file, setFile] = useState<File | null>(null);
  const [preset, setPreset] = useState("club");
  const [status, setStatus] = useState<"idle" | "uploading" | "queued" | "running" | "done" | "error">("idle");
  const [errorMsg, setErrorMsg] = useState("");
  const [audioUrl, setAudioUrl] = useState("");

  const handleGenerate = async () => {
    if (!file) return;
    setStatus("uploading");
    setErrorMsg("");

    try {
      // 1. Upload the file to your storage
      const url = await uploadStem(file);
      if (!url) throw new Error("Upload failed");

      // 2. Start the DJ drop job
      setStatus("queued");
      const res = await fetch("/api/dj-drop", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url, preset }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Failed to start drop");

      const jobId = data.jobId;

      // 3. Poll for completion
      setStatus("running");
      const interval = setInterval(async () => {
        const pollRes = await fetch(`/api/dj-drop?id=${jobId}`);
        const pollData = await pollRes.json();

        if (pollData.status === "done") {
          clearInterval(interval);
          setStatus("done");
          setAudioUrl(pollData.fileUrl);
        } else if (pollData.status === "error") {
          clearInterval(interval);
          setStatus("error");
          setErrorMsg(pollData.error || "The drop failed.");
        }
      }, 3000); // Check every 3 seconds

    } catch (e: any) {
      setStatus("error");
      setErrorMsg(e.message);
    }
  };

  return (
    <div className="mt-8 rounded-2xl border border-slate-700 bg-slate-800 p-6 shadow-xl w-full max-w-2xl mx-auto">
      <div className="mb-6">
        <h2 className="text-xl font-bold text-white">DJ Drop Generator</h2>
        <p className="text-sm text-slate-400 mt-1">Turn your voice into a radio-ready DJ drop.</p>
      </div>

      <div className="space-y-4">
        {/* File Input */}
        <div>
          <label className="block text-sm font-medium text-slate-300 mb-1">Upload Voice Note (MP3/WAV)</label>
          <input
            type="file"
            accept="audio/*"
            onChange={(e) => setFile(e.target.files?.[0] || null)}
            className="block w-full text-sm text-slate-400 file:mr-4 file:py-2 file:px-4 file:rounded-full file:border-0 file:text-sm file:font-semibold file:bg-slate-700 file:text-white hover:file:bg-slate-600"
          />
        </div>

        {/* Preset Selector */}
        <div>
          <label className="block text-sm font-medium text-slate-300 mb-1">Drop Style</label>
          <select
            value={preset}
            onChange={(e) => setPreset(e.target.value)}
            className="block w-full rounded-lg border border-slate-600 bg-slate-700 p-2.5 text-white"
          >
            {PRESETS.map((p) => (
              <option key={p.id} value={p.id}>{p.label}</option>
            ))}
          </select>
        </div>

        {/* Action Button */}
        <button
          onClick={handleGenerate}
          disabled={!file || status === "uploading" || status === "queued" || status === "running"}
          className="w-full rounded-lg bg-blue-600 px-4 py-3 font-semibold text-white hover:bg-blue-500 disabled:bg-slate-600 disabled:text-slate-400"
        >
          {status === "idle" && "Generate DJ Drop"}
          {status === "uploading" && "Uploading..."}
          {status === "queued" && "Queued..."}
          {status === "running" && "Generating Drop..."}
          {status === "done" && "Generate Another"}
        </button>

        {/* Error Message */}
        {errorMsg && <p className="text-sm text-red-400 mt-2">{errorMsg}</p>}

        {/* Result Player */}
        {status === "done" && audioUrl && (
          <div className="mt-4 rounded-lg bg-slate-900 p-4">
            <p className="text-sm text-green-400 font-semibold mb-2">🎉 Your DJ Drop is ready!</p>
            <audio controls src={audioUrl} className="w-full" />
            <a href={audioUrl + "&dl=1"} download className="mt-2 inline-block text-xs text-blue-400 underline">
              Download WAV
            </a>
          </div>
        )}
      </div>
    </div>
  );
}
