# How to Upload Reference Files to GitHub

This guide walks you through uploading your sample videos, thumbnails, and motion graphics to the NEURO Reference Library.

## Option 1: Upload via GitHub Website (Easiest)

### Step 1: Open the Repository
1. Go to https://github.com/neurobot-w/AI-Media-Operations-System-004
2. Click on the `reference/` folder
3. Navigate to the subfolder where you want to upload files

### Step 2: Upload Files
1. Click the **"Add file"** button (top right)
2. Click **"Upload files"**
3. Drag and drop your files from your laptop into the browser window
4. Wait for the upload to complete

### Step 3: Commit Changes
1. In the "Commit changes" box, add a description:
   - Example: "Add reference videos from @originsdocus"
2. Make sure "Commit directly to the main branch" is selected
3. Click **"Commit changes"**

### Repeat for each folder:
- `reference/videos/originsdocus/` → Your @originsdocus videos
- `reference/videos/other_channels/` → Videos from other channels
- `reference/thumbnails/originsdocus/` → Your @originsdocus thumbnails
- `reference/thumbnails/other_channels/` → Thumbnails from other channels
- `reference/motion_graphics/2d_samples/` → 2D motion graphics
- `reference/motion_graphics/3d_samples/` → 3D motion graphics
- `reference/motion_graphics/transitions/` → Transition effects

---

## Option 2: Upload via Git Command Line

### Step 1: Clone the Repository
```bash
# Open Terminal (Mac/Linux) or Git Bash (Windows)

# Clone the repo
git clone https://github.com/neurobot-w/AI-Media-Operations-System-004.git
cd AI-Media-Operations-System-004
```

### Step 2: Organize Your Files
Create a temporary folder on your laptop and organize your files:

```
~/Desktop/reference_upload/
├── videos/
│   ├── JDf0nW49_44.mp4          ← rename to YouTube ID
│   └── 3kV5Vcu5ofg.mp4          ← rename to YouTube ID
├── thumbnails/
│   ├── thumb_001.jpg
│   ├── thumb_002.jpg
│   └── thumb_003.jpg
└── motion_graphics/
    ├── title_card_001.mp4
    ├── globe_rotate_001.mp4
    └── whip_pan_001.mp4
```

### Step 3: Copy Files to the Repo
```bash
# From the repo directory

# Copy videos
cp ~/Desktop/reference_upload/videos/*.mp4 reference/videos/originsdocus/

# Copy thumbnails
cp ~/Desktop/reference_upload/thumbnails/*.jpg reference/thumbnails/originsdocus/

# Copy motion graphics
cp ~/Desktop/reference_upload/motion_graphics/*.mp4 reference/motion_graphics/2d_samples/
```

### Step 4: Commit and Push
```bash
# Stage all new files
git add reference/

# Commit with a descriptive message
git commit -m "Add reference assets: videos, thumbnails, motion graphics"

# Push to GitHub
git push origin main
```

---

## Option 3: Use the Setup Script (Automated)

### Step 1: Download the Script
```bash
# Clone the repo (if you haven't already)
git clone https://github.com/neurobot-w/AI-Media-Operations-System-004.git
cd AI-Media-Operations-System-004
```

### Step 2: Run the Script
```bash
# Make the script executable
chmod +x reference/setup_reference.sh

# Run the script
./reference/setup_reference.sh
```

### Step 3: Follow the Prompts
The script will ask you:
1. Where are your @originsdocus videos?
2. Where are your other channel videos?
3. Where are your @originsdocus thumbnails?
4. Where are your other channel thumbnails?
5. Where are your 2D motion graphics?
6. Where are your 3D motion graphics?
7. Where are your transition effects?
8. Do you want to commit and push?

---

## File Naming Conventions

### Videos
- **Use the YouTube video ID** as the filename
- Example: `JDf0nW49_44.mp4` (not `my_video.mp4`)
- This makes it easy to trace back to the source

### Thumbnails
- **Number them sequentially**: `thumb_001.jpg`, `thumb_002.jpg`, etc.
- **Keep the original aspect ratio** (usually 16:9)
- **Compress if needed**: Use `jpegoptim` or `ImageOptim` to reduce file size

### Motion Graphics
- **Use descriptive names**: `title_card_001.mp4`, `globe_rotate_001.mp4`
- **Include the type**: `title_card`, `lower_third`, `globe_rotate`, etc.
- **Number them sequentially** within each type

---

## Large Files (>50MB)

If you have large video files (>50MB), use Git LFS:

### Step 1: Install Git LFS
```bash
# Mac
brew install git-lfs

# Windows
# Download from https://git-lfs.github.com/

# Linux
sudo apt-get install git-lfs
```

### Step 2: Set Up Git LFS
```bash
# In the repo directory
git lfs install

# Track video files
git lfs track "reference/videos/**/*.mp4"
git lfs track "reference/videos/**/*.mov"
git lfs track "reference/motion_graphics/**/*.mp4"

# Commit the .gitattributes file
git add .gitattributes
git commit -m "Track video files with Git LFS"
```

### Step 3: Upload Files
```bash
# Copy your files as usual
cp /path/to/your/video.mp4 reference/videos/originsdocus/

# Commit and push (Git LFS handles the large files)
git add reference/
git commit -m "Add reference videos"
git push origin main
```

---

## Troubleshooting

### "File too large" error
- Use Git LFS (see above)
- Or compress the video: `ffmpeg -i input.mp4 -crf 28 output.mp4`

### "Permission denied" error
- Make sure you're logged in to GitHub: `gh auth status`
- Or use a Personal Access Token

### "Repository not found" error
- Make sure you have access to the repository
- Check the URL: `https://github.com/neurobot-w/AI-Media-Operations-System-004`

### Files not showing up on GitHub
- Wait a few minutes for GitHub to process
- Check if you committed: `git status`
- Check if you pushed: `git log --oneline -5`

---

## After Uploading

Once your files are uploaded:

1. **Run Analysis**: Go to Reference Intelligence Studio → Upload → Analyze
2. **Generate Style Profile**: The system will create a `documentary_style_profile.yaml`
3. **Approve Profile**: Review and approve it in the UI
4. **Set as Default**: Make it the default for all new projects
5. **Verify**: Run a test render to confirm the style is applied

---

## Quick Reference: Folder Locations

| File Type | Folder | Naming Convention |
|-----------|--------|-------------------|
| @originsdocus videos | `reference/videos/originsdocus/` | `YouTubeID.mp4` |
| Other channel videos | `reference/videos/other_channels/` | `YouTubeID.mp4` |
| @originsdocus thumbnails | `reference/thumbnails/originsdocus/` | `thumb_001.jpg` |
| Other channel thumbnails | `reference/thumbnails/other_channels/` | `thumb_001.jpg` |
| 2D motion graphics | `reference/motion_graphics/2d_samples/` | `type_001.mp4` |
| 3D motion graphics | `reference/motion_graphics/3d_samples/` | `type_001.mp4` |
| Transition effects | `reference/motion_graphics/transitions/` | `type_001.mp4` |
| Analysis outputs | `reference/analysis/` | `YouTubeID/` |
| Style profiles | `reference/profiles/` | `channel-reference.yaml` |
| Style guides | `reference/style_guides/` | `channel-style-guide.md` |
