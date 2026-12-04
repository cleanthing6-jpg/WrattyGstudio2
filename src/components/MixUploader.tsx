"use client";
import { useRef, useState } from "react";
import { uploadStem } from "@/lib/freeUpload";

function sanitizeName(name: string): string {
  const dot = name.lastIndexOf(".");
  const ext = dot >= 0 ? name.slice(dot).toLowerCase() : "";
  const base = (dot >= 0 ? name.slice(0, dot) : name)
    .replace(/[^A-Za-z0-9._-]/g, "_")
    .slice(0, 60);
  return `${base || "stem"}${ext}`;
}


export default function MixUploader({ onReady }: { onReady: (url: string, name: string) => void }) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState(0);
  const [error, setError] = useState("");

  const pick = async (files: FileList | null) => {
    const arr = files ? Array.from(files) : [];
    if (!arr.length) return;
    setError("");
    setBusy(true);
    setProgress(0);
    try {
      for (const file of arr) {
        const url = await uploadStem(file, "stems", (pct) => setProgress(pct));
        onReady(url, file.name);
      }
    } catch (e: any) {
      setError("Upload error: " + (e && e.message ? e.message : "unknown"));
    }
    setBusy(false);
    if (inputRef.current) inputRef.current.value = "";
  };

  return (
    <div>
      <label className="block border-2 border-dashed border-slate-200 hover:border-gray-500 rounded-xl p-8 text-center cursor-pointer transition">
        <input
          ref={inputRef}
          type="file"
          multiple
          accept="audio/*,.mp3,.wav,.flac,.aac,.ogg"
          className="hidden"
          onChange={(e) => pick(e.target.files)}
        />
        {busy ? (
          <div className="text-green-600 font-bold">Uploading… {progress}% ⏳</div>
        ) : (
          <div>
            <div className="text-3xl mb-2">🎙️</div>
            <div className="text-gray-400">Tap to choose audio files</div>
            <div className="text-gray-600 text-sm">WAV, FLAC or MP3 256kbps+ · up to 128MB</div>
            <div className="text-gray-600 text-sm">Full song to split, or stems to mix — lead, backups, ad-libs, beat</div>
          </div>
        )}
      </label>
      {error && <p className="mt-3 text-red-500 text-sm font-semibold break-all">{error}</p>}
    </div>
  );
}
