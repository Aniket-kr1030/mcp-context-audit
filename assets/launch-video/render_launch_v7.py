import subprocess, os
from PIL import Image
ASSETS=os.path.expanduser("~/workspace/goals/daily-build-in-public-projects-and-social-drafts/projects/mcp-context-audit/assets/launch-video")
VO=[4.934,5.577,5.088,5.031,4.586,4.970,3.669,2.825]
SCENE=[d+0.55 for d in VO]; SCENE[-1]=VO[-1]+1.50
B=[0.0]
for d in SCENE: B.append(B[-1]+d)
print("boundaries",[round(x,3) for x in B])
# v7: hook scene1 intact frame0 -> what/how scenes2-7 -> Day two trimmed -> short hook repeat end card
hook_end=B[1]              # 5.484
what_end=B[7]              # 37.708 start of Day two
close_end=B[7]+3.20        # Day two narration (0.22+2.825) + short hold
rep_start, rep_end = 3.90, B[1]   # settled hook, presenter gesture, caption
rep_dur=rep_end-rep_start
total=hook_end+(what_end-hook_end)+(close_end-what_end)+rep_dur
print(f"hook 0-{hook_end:.3f} what/how {hook_end:.3f}-{what_end:.3f} close {what_end:.3f}-{close_end:.3f} repeat {rep_dur:.3f}s total {total:.3f}")
for fmt in ["vertical","wide"]:
    src=f"{ASSETS}/launch-v6-{fmt}.mp4"; out=f"{ASSETS}/launch-v7-{fmt}.mp4"
    # video segments
    fc=(
     f"[0:v]trim=0:{hook_end:.3f},setpts=PTS-STARTPTS,fps=30[v0];"
     f"[0:v]trim={hook_end:.3f}:{what_end:.3f},setpts=PTS-STARTPTS,fps=30[v1];"
     f"[0:v]trim={what_end:.3f}:{close_end:.3f},setpts=PTS-STARTPTS,fps=30[v2];"
     f"[0:v]trim={rep_start:.3f}:{rep_end:.3f},setpts=PTS-STARTPTS,fps=30,"
     f"fade=t=in:st=0:d=0.25,fade=t=out:st={rep_dur-0.35:.3f}:d=0.35[v3];"
     f"[0:a]atrim=0:{hook_end:.3f},asetpts=PTS-STARTPTS[a0];"
     f"[0:a]atrim={hook_end:.3f}:{what_end:.3f},asetpts=PTS-STARTPTS[a1];"
     f"[0:a]atrim={what_end:.3f}:{close_end:.3f},asetpts=PTS-STARTPTS[a2];"
     # repeat audio: piano tail from end of v6, padded, faded (no repeated narration)
     f"[0:a]atrim=40.90:42.033,asetpts=PTS-STARTPTS,apad=whole_dur={rep_dur:.3f},"
     f"atrim=0:{rep_dur:.3f},afade=t=out:st={rep_dur-0.4:.3f}:d=0.4[a3];"
     f"[v0][a0][v1][a1][v2][a2][v3][a3]concat=n=4:v=1:a=1[vout][aout]"
    )
    subprocess.run(["ffmpeg","-v","error","-y","-i",src,"-filter_complex",fc,
      "-map","[vout]","-map","[aout]","-c:v","libx264","-preset","medium","-crf","17",
      "-profile:v","high","-pix_fmt","yuv420p","-c:a","aac","-b:a","192k","-ar","48000",
      "-movflags","+faststart",out],check=True)
    print(out)
# covers from settled hook frame (t=3.4, complete card) + frame0 check
for fmt in ["vertical","wide"]:
    subprocess.run(["ffmpeg","-v","error","-y","-ss","3.4","-i",f"{ASSETS}/launch-v7-{fmt}.mp4",
      "-frames:v","1","-q:v","3",f"{ASSETS}/cover-v7-{fmt}.jpg"],check=True)
# contact sheet: frame0, hook settled, scenes2-7 mids, Day two, repeat close ; vertical row + wide row
times=[0.0,3.4]+[B[i]+SCENE[i]*0.68 for i in range(1,7)]+[what_end+1.8,total-0.8]
labels=["frame0 hook","hook settled","tools speak","measured","finds","fix","trust","lean","day two","hook repeat"]
sheet=Image.new("RGB",(len(times)*280+10,480+162+40),(40,40,44))
for i,t in enumerate(times):
  for row,(fmt,w,h,y) in enumerate([("vertical",270,480,10),("wide",270,152,500)]):
    p=f"/tmp/v7sheet{row}_{i}.jpg"
    subprocess.run(["ffmpeg","-v","error","-y","-ss",f"{t:.3f}","-i",f"{ASSETS}/launch-v7-{fmt}.mp4",
      "-frames:v","1","-vf",f"scale={w}:{h}",p],check=True)
    sheet.paste(Image.open(p),(10+i*280,y))
sheet.save(f"{ASSETS}/contact-sheet-v7.jpg",quality=90)
print("times",[round(t,2) for t in times]); print(labels); print("total",round(total,3))
