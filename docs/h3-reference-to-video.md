# MiniMax H3 with reference images and video

Five workflows in ComfyUI's workflow list (`w`). All use the Ref2VA model. Copies are in
`backend/asset_studio/vendor/h3_workflows`; `installer/install-minimax-director.ps1` installs them.

| Workflow | Use it for |
| --- | --- |
| H3 1 - Images + Video (all in one) | Up to 9 pictures and 3 videos, one menu for quality or speed |
| H3 2 - Images + Video (FastH3 Omni 8 steps) | The same inputs with the FastH3 Omni model |
| H3 3 - Character Swap | Replace the person in a video with the person in a picture |
| H3 4 - Exact Motion | Follow the pose of a video exactly, with the look from pictures |
| H3 5 - Director timeline (24 GB) | Several shots on a timeline |

`AssetStudioH3ReferenceVideo` converts a clip of any frame rate to the 24 fps that H3 assumes, trims
it to the length of the new video and decodes it at a reduced size. `use_sound` is off by default:
when it is on, the sound becomes `<Audio N>`.

`AssetStudioH3QualityMode` selects the LoRA, step count, sampler and flow shift that belong together.

Extra files, under `ComfyUI/models`:

| Folder | File | Source on Hugging Face |
| --- | --- | --- |
| loras | minimax_h3_ref2v_turbo_fusion_8step_v1.0_lite_r32_pruned_comfyui, and 4step | lightx2v/Minimax-H3-Turbo-Fusion |
| loras | minimax_h3_ref2v_turbo_8step_v1.1_768p_comfyui_bf16 | lightx2v/Minimax-h3-Turbo |
| loras | pika_h3_flex_ref2va_v1_bf16, minimax_h3_ref2v_turbo_4step_v0.1_comfyui_bf16 | Comfy-Org/MiniMax-H3 |
| loras | h3_character_swap_v1.5 | akatz-ai/MiniMax-H3-Character-Swap-LoRA |
| model_patches | minimax_h3_fun_controlnet_union_2.0_pruned_int8_convrot, and the first version | Comfy-Org/MiniMax-H3 |
| latent_upscale_models | minimax_h3_latent_upscaler_3d_v1_bf16 | Comfy-Org/MiniMax-H3 |
| diffusion_models | fasth3_omniref_8step_pruned_int8_convrot | FastVideo/FastH3-OmniRef-Comfy |
| checkpoints, diffusion_models | sdpose_wholebody_fp16, rt_detr_v4-x-hgnet_fp16 | Comfy-Org/SDPose |

Test: `data/vendor/ComfyUI/.venv/Scripts/python.exe backend/h3_reference_test.py`
