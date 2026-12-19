#!/bin/bash
# =============================================================================
# NEURO Reference Library - Setup Script
# =============================================================================
# Run this script on your laptop to organize your reference files and upload
# them to the GitHub repository.
#
# Usage:
#   chmod +x setup_reference.sh
#   ./setup_reference.sh
#
# =============================================================================

set -euo pipefail

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

REPO_URL="https://github.com/neurobot-w/AI-Media-Operations-System-004.git"
REPO_DIR="AI-Media-Operations-System-004"

echo -e "${BLUE}========================================${NC}"
echo -e "${BLUE} NEURO Reference Library Setup${NC}"
echo -e "${BLUE}========================================${NC}"
echo ""

# Check if git is installed
if ! command -v git &> /dev/null; then
    echo -e "${RED}Error: git is not installed.${NC}"
    echo "Please install git first: https://git-scm.com/downloads"
    exit 1
fi

# Check if the repo already exists
if [ -d "$REPO_DIR" ]; then
    echo -e "${YELLOW}Repository already exists. Pulling latest changes...${NC}"
    cd "$REPO_DIR"
    git pull origin main
else
    echo -e "${BLUE}Cloning repository...${NC}"
    git clone "$REPO_URL"
    cd "$REPO_DIR"
fi

# Create the reference folder structure
echo -e "${BLUE}Creating reference folder structure...${NC}"
mkdir -p reference/{videos/{originsdocus,other_channels},thumbnails/{originsdocus,other_channels},motion_graphics/{2d_samples,3d_samples,transitions},analysis/{originsdocus_jdf0nw49_44,originsdocus_3kV5Vcu5ofg},profiles,style_guides}

# Create .gitkeep files
for dir in \
  reference/videos/originsdocus \
  reference/videos/other_channels \
  reference/thumbnails/originsdocus \
  reference/thumbnails/other_channels \
  reference/motion_graphics/2d_samples \
  reference/motion_graphics/3d_samples \
  reference/motion_graphics/transitions \
  reference/analysis/originsdocus_jdf0nw49_44 \
  reference/analysis/originsdocus_3kV5Vcu5ofg \
  reference/profiles \
  reference/style_guides; do
  touch "$dir/.gitkeep"
done

echo -e "${GREEN}✓ Folder structure created${NC}"
echo ""

# Interactive file organization
echo -e "${BLUE}========================================${NC}"
echo -e "${BLUE} Organize Your Reference Files${NC}"
echo -e "${BLUE}========================================${NC}"
echo ""
echo "This script will help you organize your reference files into the correct folders."
echo "You can press Enter to skip any category."
echo ""

# Function to organize files
organize_files() {
    local category=$1
    local target_dir=$2
    local description=$3
    
    echo -e "${YELLOW}$description${NC}"
    echo "Enter the path to your $category (or press Enter to skip):"
    read -r source_path
    
    if [ -z "$source_path" ]; then
        echo -e "${YELLOW}Skipping $category...${NC}"
        echo ""
        return
    fi
    
    if [ ! -e "$source_path" ]; then
        echo -e "${RED}Error: Path '$source_path' does not exist.${NC}"
        echo ""
        return
    fi
    
    if [ -d "$source_path" ]; then
        # Copy all files from directory
        echo -e "${BLUE}Copying files from $source_path to $target_dir...${NC}"
        cp -r "$source_path"/* "$target_dir/"
    else
        # Copy single file
        echo -e "${BLUE}Copying $source_path to $target_dir...${NC}"
        cp "$source_path" "$target_dir/"
    fi
    
    echo -e "${GREEN}✓ Files copied successfully${NC}"
    echo ""
}

# Organize videos
echo -e "${BLUE}--- VIDEOS ---${NC}"
echo "Where are your reference videos from @originsdocus?"
echo "(e.g., /Users/you/Downloads/originsdocus_videos)"
read -r videos_path
if [ -n "$videos_path" ] && [ -d "$videos_path" ]; then
    echo -e "${BLUE}Copying videos...${NC}"
    for file in "$videos_path"/*.{mp4,mov,mkv,webm,m4v}; do
        if [ -f "$file" ]; then
            cp "$file" reference/videos/originsdocus/
            echo -e "${GREEN}  ✓ $(basename "$file")${NC}"
        fi
    done
fi

echo ""
echo "Where are your reference videos from other channels?"
echo "(e.g., /Users/you/Downloads/other_channels)"
read -r other_videos_path
if [ -n "$other_videos_path" ] && [ -d "$other_videos_path" ]; then
    echo -e "${BLUE}Copying videos...${NC}"
    for file in "$other_videos_path"/*.{mp4,mov,mkv,webm,m4v}; do
        if [ -f "$file" ]; then
            cp "$file" reference/videos/other_channels/
            echo -e "${GREEN}  ✓ $(basename "$file")${NC}"
        fi
    done
fi

# Organize thumbnails
echo ""
echo -e "${BLUE}--- THUMBNAILS ---${NC}"
echo "Where are your thumbnails from @originsdocus?"
echo "(e.g., /Users/you/Downloads/originsdocus_thumbnails)"
read -r thumbs_path
if [ -n "$thumbs_path" ] && [ -d "$thumbs_path" ]; then
    echo -e "${BLUE}Copying thumbnails...${NC}"
    for file in "$thumbs_path"/*.{jpg,jpeg,png,webp}; do
        if [ -f "$file" ]; then
            cp "$file" reference/thumbnails/originsdocus/
            echo -e "${GREEN}  ✓ $(basename "$file")${NC}"
        fi
    done
fi

echo ""
echo "Where are your thumbnails from other channels?"
echo "(e.g., /Users/you/Downloads/other_thumbnails)"
read -r other_thumbs_path
if [ -n "$other_thumbs_path" ] && [ -d "$other_thumbs_path" ]; then
    echo -e "${BLUE}Copying thumbnails...${NC}"
    for file in "$other_thumbs_path"/*.{jpg,jpeg,png,webp}; do
        if [ -f "$file" ]; then
            cp "$file" reference/thumbnails/other_channels/
            echo -e "${GREEN}  ✓ $(basename "$file")${NC}"
        fi
    done
fi

# Organize motion graphics
echo ""
echo -e "${BLUE}--- MOTION GRAPHICS ---${NC}"
echo "Where are your 2D motion graphics samples?"
echo "(e.g., /Users/you/Downloads/motion_graphics_2d)"
read -r mg2d_path
if [ -n "$mg2d_path" ] && [ -d "$mg2d_path" ]; then
    echo -e "${BLUE}Copying 2D motion graphics...${NC}"
    for file in "$mg2d_path"/*.{mp4,mov,gif}; do
        if [ -f "$file" ]; then
            cp "$file" reference/motion_graphics/2d_samples/
            echo -e "${GREEN}  ✓ $(basename "$file")${NC}"
        fi
    done
fi

echo ""
echo "Where are your 3D motion graphics samples?"
echo "(e.g., /Users/you/Downloads/motion_graphics_3d)"
read -r mg3d_path
if [ -n "$mg3d_path" ] && [ -d "$mg3d_path" ]; then
    echo -e "${BLUE}Copying 3D motion graphics...${NC}"
    for file in "$mg3d_path"/*.{mp4,mov,gif}; do
        if [ -f "$file" ]; then
            cp "$file" reference/motion_graphics/3d_samples/
            echo -e "${GREEN}  ✓ $(basename "$file")${NC}"
        fi
    done
fi

echo ""
echo "Where are your transition effect samples?"
echo "(e.g., /Users/you/Downloads/transitions)"
read -r trans_path
if [ -n "$trans_path" ] && [ -d "$trans_path" ]; then
    echo -e "${BLUE}Copying transitions...${NC}"
    for file in "$trans_path"/*.{mp4,mov,gif}; do
        if [ -f "$file" ]; then
            cp "$file" reference/motion_graphics/transitions/
            echo -e "${GREEN}  ✓ $(basename "$file")${NC}"
        fi
    done
fi

# Summary
echo ""
echo -e "${BLUE}========================================${NC}"
echo -e "${BLUE} Summary${NC}"
echo -e "${BLUE}========================================${NC}"
echo ""
echo "Files in reference/videos/originsdocus/:"
ls -1 reference/videos/originsdocus/ 2>/dev/null | head -10 || echo "  (empty)"
echo ""
echo "Files in reference/thumbnails/originsdocus/:"
ls -1 reference/thumbnails/originsdocus/ 2>/dev/null | head -10 || echo "  (empty)"
echo ""
echo "Files in reference/motion_graphics/2d_samples/:"
ls -1 reference/motion_graphics/2d_samples/ 2>/dev/null | head -10 || echo "  (empty)"
echo ""

# Ask to commit
echo -e "${YELLOW}Do you want to commit and push these files to GitHub? (y/n)${NC}"
read -r commit_choice

if [ "$commit_choice" = "y" ] || [ "$commit_choice" = "Y" ]; then
    echo -e "${BLUE}Committing and pushing...${NC}"
    git add reference/
    git commit -m "Add reference assets for style calibration"
    git push origin main
    echo -e "${GREEN}✓ Files pushed to GitHub successfully${NC}"
else
    echo -e "${YELLOW}Files copied but not committed. You can commit later with:${NC}"
    echo "  git add reference/"
    echo "  git commit -m 'Add reference assets'"
    echo "  git push origin main"
fi

echo ""
echo -e "${GREEN}========================================${NC}"
echo -e "${GREEN} Setup Complete!${NC}"
echo -e "${GREEN}========================================${NC}"
echo ""
echo "Next steps:"
echo "1. Go to the Reference Intelligence Studio in your app"
echo "2. Upload and analyze the new reference videos"
echo "3. Generate and approve style profiles"
echo "4. Set the profile as default for all new projects"
echo ""
