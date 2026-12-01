# Copyright 2025 Amazon.com, Inc. or its affiliates.
# SPDX-License-Identifier: Apache-2.0

"""
Page builder module for PDF to HTML conversion.

This module provides functionality to build HTML pages from BDA result elements,
using page indices and reading order to ensure correct page generation.
"""

import os
import logging
import shutil
from typing import Dict, Any

# Set up module-level logger
logger = logging.getLogger(__name__)


def handle_image_element(element_tag, element, output_dir):
    """
    Handle image elements by fixing src attributes and copying files if needed.

    Args:
        element_tag: The HTML element tag containing the image
        element: The element data from BDA result
        output_dir: Directory where images are stored

    Returns:
        bool: True if any images were fixed, False otherwise
    """
    # Check if we have crop_images
    if not element.get("crop_images"):
        return False

    # Get the crop image path and filename
    crop_image_path = element["crop_images"][0]
    crop_image_filename = os.path.basename(crop_image_path)
    base_crop_filename = os.path.splitext(crop_image_filename)[0]

    # Find all img tags in the element
    img_tags = element_tag.find_all("img")
    if not img_tags:
        return False

    # Create the extracted_html directory path
    html_output_dir = os.path.join(output_dir, "extracted_html")
    os.makedirs(html_output_dir, exist_ok=True)

    fixed_count = 0
    for img_tag in img_tags:
        old_src = img_tag.get("src", "")

        # Extract just the filename from the src
        src_filename = os.path.basename(old_src.replace("./", "").strip())

        # Check if the src already matches the crop image
        expected_filename = f"{base_crop_filename}.png"

        if src_filename == expected_filename:
            # No need to change anything
            continue

        # If the src is different, we need to copy the crop image with the src name
        logger.debug(f"Image mismatch detected: element_id={element.get('id')}")
        logger.debug(f"  crop_image: {crop_image_path}")
        logger.debug(f"  img src: {old_src}")

        # Find the crop image file in the output directory
        crop_image_file = None
        for root, dirs, files in os.walk(output_dir):
            for file in files:
                if file == expected_filename:
                    crop_image_file = os.path.join(root, file)
                    break
            if crop_image_file:
                break

        if not crop_image_file:
            logger.warning(f"Could not find crop image file: {expected_filename}")
            continue

        # Copy the crop image to match the src in the HTML
        dest_file = os.path.join(html_output_dir, src_filename)
        try:
            shutil.copy2(crop_image_file, dest_file)
            logger.debug(
                f"Copied image {crop_image_file} to {dest_file} to match HTML src"
            )
            fixed_count += 1
        except Exception as e:
            logger.warning(
                f"Failed to copy image file {crop_image_file} to {dest_file}: {e}"
            )

    return fixed_count > 0


def build_html_data(
    result_data: Dict[str, Any], output_dir: str, is_single_page: bool = False
) -> Dict[str, Any]:
    """
    Build HTML pages from BDA result elements.

    Args:
        result_data: The BDA result data containing elements and pages
        output_dir: Directory to save HTML files
        is_single_page: Whether to use the single continuous HTML from document.representation.html

    Returns:
        Dict containing paths to extracted HTML files
    """
    logger.debug("Building document from elements")
    extracted_html_files = []

    # Create a subdirectory for extracted HTML files
    html_output_dir = os.path.join(output_dir, "extracted_html")
    os.makedirs(html_output_dir, exist_ok=True)

    # A provider page can represent separate cells as identical paragraphs, even
    # without a <table>. Keep every occurrence until the source PDF is reconciled.
    page_fragments = []
    for i, page in enumerate(result_data.get("pages", [])):
        fragment = (page.get("representation") or {}).get("html") or ""
        if not fragment:
            logger.warning(f"Page {i+1} has no HTML representation")
        page_fragments.append(fragment)

    if not is_single_page:
        for i, page_html in enumerate(page_fragments):
            if not page_html:
                continue
            # Create individual page HTML file
            page_file_path = os.path.join(html_output_dir, f"page-{i}.html")
            try:
                with open(page_file_path, "w", encoding="utf-8") as f:
                    f.write('<!DOCTYPE html>\n<html lang="en">\n<head>\n')
                    f.write('    <meta charset="UTF-8">\n')
                    f.write(
                        '    <meta name="viewport" content="width=device-width, initial-scale=1.0">\n'
                    )
                    f.write(f"    <title>Page {i+1}</title>\n")
                    f.write(
                        "    <style>\n        body { font-family: Arial, sans-serif; line-height: 1.6; }\n    </style>\n"
                    )
                    f.write("</head>\n<body>\n")
                    f.write(page_html)
                    f.write("\n</body>\n</html>")

                extracted_html_files.append(page_file_path)
                logger.debug(f"Created HTML file for page {i+1}: {page_file_path}")
            except Exception as e:
                logger.error(f"Error writing page HTML file {page_file_path}: {e}")

    else:
        # Create combined HTML file
        combined_html_parts = [
            "<!DOCTYPE html>",
            '<html lang="en">',
            "<head>",
            '    <meta charset="UTF-8">',
            '    <meta name="viewport" content="width=device-width, initial-scale=1.0">',
            f'    <title>{"Document" if "metadata" not in result_data else result_data["metadata"].get("asset_id", "Document")}</title>',
            "    <style>",
            "        body { font-family: Arial, sans-serif; line-height: 1.6; }",
            "        .page-break { page-break-after: always; margin-bottom: 30px; border-bottom: 1px dashed #ccc; }",
            "    </style>",
            "</head>",
            "<body>",
            "<nav><ul>"
        ]
        pages = []
        for i, page_html in enumerate(page_fragments):
            menu_link = f'<li><a href="#page-{i}">Page {i+1}</a></li>'
            combined_html_parts.append(menu_link)

            pages.append(f'<div id="page-{i}" class="page">')
            pages.append(page_html)
            pages.append("</div>")
            if i < len(page_fragments) - 1:
                pages.append('<div class="page-break"></div>')

        combined_html_parts.append("</ul></nav>")
        combined_html_parts.extend(pages)
        combined_html_parts.append("</body>\n</html>")
        combined_html = "\n".join(combined_html_parts)
        try:
            combined_file_path = os.path.join(html_output_dir, "remediated.html")
            with open(combined_file_path, "w", encoding="utf-8") as f:
                f.write(combined_html)
            extracted_html_files.insert(
                0, combined_file_path
            )  # Put the combined file first in the list
            logger.debug(f"Created combined HTML file: {combined_file_path}")
        except Exception as e:
            logger.error(f"Error creating combined HTML file {combined_file_path}: {e}")

    copy_all_images_to_html_dir(output_dir, html_output_dir)

    return {
        "html_files": extracted_html_files,
    }


def copy_all_images_to_html_dir(output_dir, html_output_dir):
    """
    Copy all image files to the extracted_html directory.

    Args:
        output_dir: Base output directory
        html_output_dir: HTML output directory
    """
    logger.debug("Copying all image files to HTML directory...")

    # Find all image files in the output directory
    image_files = []
    for root, dirs, files in os.walk(output_dir):
        for file in files:
            if file.endswith(".png") or file.endswith(".jpg"):
                image_files.append(os.path.join(root, file))

    logger.debug(f"Found {len(image_files)} image files")

    # Copy each image file to the HTML directory
    copied_files = 0
    for image_file in image_files:
        try:
            dest_file = os.path.join(html_output_dir, os.path.basename(image_file))
            if not os.path.exists(dest_file):
                shutil.copy2(image_file, dest_file)
                copied_files += 1
                logger.debug(f"Copied image file: {image_file} -> {dest_file}")
        except Exception as e:
            logger.warning(f"Failed to copy image file {image_file}: {e}")

    logger.debug(f"Copied {copied_files} image files to HTML directory")
