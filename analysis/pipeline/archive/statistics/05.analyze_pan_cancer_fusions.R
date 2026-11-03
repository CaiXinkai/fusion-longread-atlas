#!/usr/bin/env Rscript

# Pan-cancer statistics for final Gene-pair, Breakpoint and Isoform sets.
# Definition: Cancer-specific candidate detected in at least two cancer types.
# Usage: Rscript 05.analyze_pan_cancer_fusions.R [project_root] [output_dir]

pkgs <- c("data.table", "ggplot2", "scales", "svglite", "patchwork")
missing <- pkgs[!vapply(pkgs, requireNamespace, logical(1), quietly = TRUE)]
if (length(missing)) stop("Missing R packages: ", paste(missing, collapse = ", "))
suppressPackageStartupMessages({
  library(data.table); library(ggplot2); library(scales)
  library(svglite); library(patchwork)
})

args <- commandArgs(trailingOnly = TRUE)
script_arg <- grep("^--file=", commandArgs(FALSE), value = TRUE)
script_path <- if (length(script_arg)) normalizePath(sub("^--file=", "", script_arg[1]), winslash = "/", mustWork = FALSE) else NA_character_

find_root <- function() {
  explicit <- if (length(args) >= 1 && nzchar(args[1])) args[1] else NA_character_
  env_root <- Sys.getenv("FUSION_PROJECT_ROOT", unset = NA_character_)
  script_root <- if (!is.na(script_path)) file.path(dirname(script_path), "..", "..") else NA_character_
  wd <- normalizePath(getwd(), winslash = "/", mustWork = FALSE)
  known <- "E:/0_厦门大学/实验室项目/Fusion_longread"
  candidates <- unique(c(explicit, env_root, script_root, wd, dirname(wd), dirname(dirname(wd)), known))
  candidates <- candidates[!is.na(candidates) & nzchar(candidates)]
  for (x in candidates) {
    root <- normalizePath(x, winslash = "/", mustWork = FALSE)
    stage03 <- file.path(root, "analysis", "result", "03.event_isoform_classification")
    markers <- file.path(stage03, c("03_breakpoint_classification_atlas.tsv",
                                    "03_event_classification_atlas.tsv"))
    if (any(file.exists(markers))) return(root)
  }
  stop("Cannot locate Fusion_longread project root; pass it as argument 1")
}

root <- find_root()
out <- if (length(args) >= 2 && nzchar(args[2])) args[2] else
  file.path(root, "analysis", "result", "05.pan_cancer_statistics")
dir.create(out, recursive = TRUE, showWarnings = FALSE)

stage01 <- file.path(root, "analysis", "result", "01.standardized_fusion_keys")
stage03 <- file.path(root, "analysis", "result", "03.event_isoform_classification")
breakpoint_calls_file <- file.path(stage01, "01_high_confidence_breakpoint_sample_calls.tsv.gz")
if (!file.exists(breakpoint_calls_file)) breakpoint_calls_file <- file.path(stage01, "01_high_confidence_event_sample_calls.tsv.gz")
breakpoint_atlas_file <- file.path(stage03, "03_breakpoint_classification_atlas.tsv")
if (!file.exists(breakpoint_atlas_file)) breakpoint_atlas_file <- file.path(stage03, "03_event_classification_atlas.tsv")
files <- list(
  audit = file.path(stage01, "01_sample_inclusion_audit.tsv"),
  gene_pair_calls = file.path(stage01, "01_high_confidence_gene_pair_sample_calls.tsv.gz"),
  breakpoint_calls = breakpoint_calls_file,
  isoform_calls = file.path(stage01, "01_high_confidence_isoform_sample_calls.tsv.gz"),
  gene_pair_atlas = file.path(stage03, "03_gene_pair_classification_atlas.tsv"),
  breakpoint_atlas = breakpoint_atlas_file,
  isoform_atlas = file.path(stage03, "03_isoform_classification_atlas.tsv")
)
for (f in files) if (!file.exists(f)) stop("Input not found: ", f)

audit <- fread(files$audit, na.strings = c("", "NA"))
audit[, sample_id := trimws(as.character(sample_id))]
audit[, cohort := fifelse(tolower(cohort) %chin% c("cancer", "tumor", "tumour"), "Cancer", "Normal")]
audit[, included := tolower(trimws(as.character(included_in_step01))) %chin% c("true", "1", "yes") &
                    tolower(trimws(as.character(data_status))) == "available"]
samples <- unique(audit[included, .(sample_id, cohort, cancer, cell_line)], by = "sample_id")
cancer_samples <- samples[cohort == "Cancer" & !is.na(cancer) & nzchar(cancer)]
cancer_denominators <- cancer_samples[, .(cancer_type_sample_n = uniqueN(sample_id)), by = cancer]

read_classification_atlas <- function(path, level) {
  x <- fread(path, na.strings = c("", "NA"))
  x[, feature_level := level]
  x
}

# Stage 05 must not redefine cancer specificity.  It starts from the Stage 03
# labels and enforces parent-child consistency:
#   Gene pair <- Breakpoint <- Isoform.
# A pan-cancer isoform is therefore retained only when the isoform itself and
# both of its parents are Cancer-specific candidates in Stage 03.
gene_pair_all <- read_classification_atlas(files$gene_pair_atlas, "Gene pair")
breakpoint_all <- read_classification_atlas(files$breakpoint_atlas, "Breakpoint")
isoform_all <- read_classification_atlas(files$isoform_atlas, "Isoform")

is_cs <- function(x) !is.na(x) & x == "Cancer-specific candidate"
is_pan <- function(x) !is.na(x) & x == "Pan-cancer"

gene_pair_cs_ids <- gene_pair_all[is_cs(primary_class), feature_id]
breakpoint_cs_ids <- breakpoint_all[is_cs(primary_class), feature_id]

# Standardized keys are pipe-delimited.  The gene-pair parent comprises fields
# 2 and 3; the breakpoint parent comprises fields 1-5.
parent_gene_pair_id <- function(ids) {
  vapply(strsplit(as.character(ids), "|", fixed = TRUE), function(z) {
    if (length(z) >= 3) paste(z[2], z[3], sep = "|") else NA_character_
  }, character(1))
}
parent_breakpoint_id <- function(ids) {
  vapply(strsplit(as.character(ids), "|", fixed = TRUE), function(z) {
    if (length(z) >= 5) paste(z[1:5], collapse = "|") else NA_character_
  }, character(1))
}

gene_pair_pan <- gene_pair_all[
  is_cs(primary_class) & is_pan(cancer_specific_subtype) & cancer_type_count >= 2
]

breakpoint_all[, parent_gene_pair_id := parent_gene_pair_id(feature_id)]
breakpoint_pan <- breakpoint_all[
  is_cs(primary_class) & is_pan(cancer_specific_subtype) & cancer_type_count >= 2 &
    parent_gene_pair_id %chin% gene_pair_cs_ids
]

isoform_all[, `:=`(
  parent_gene_pair_id = parent_gene_pair_id(feature_id),
  parent_breakpoint_id = parent_breakpoint_id(feature_id)
)]
isoform_pan <- isoform_all[
  is_cs(primary_class) & is_pan(cancer_specific_subtype) & cancer_type_count >= 2 &
    parent_gene_pair_id %chin% gene_pair_cs_ids &
    parent_breakpoint_id %chin% breakpoint_cs_ids
]

hierarchy_audit <- rbindlist(list(
  data.table(
    feature_level = "Breakpoint",
    candidate_before_parent_check = nrow(breakpoint_all[
      is_cs(primary_class) & is_pan(cancer_specific_subtype) & cancer_type_count >= 2]),
    retained_after_parent_check = nrow(breakpoint_pan)
  ),
  data.table(
    feature_level = "Isoform",
    candidate_before_parent_check = nrow(isoform_all[
      is_cs(primary_class) & is_pan(cancer_specific_subtype) & cancer_type_count >= 2]),
    retained_after_parent_check = nrow(isoform_pan)
  )
))
hierarchy_audit[, excluded_inconsistent_parent :=
                  candidate_before_parent_check - retained_after_parent_check]
fwrite(hierarchy_audit, file.path(out, "05_hierarchical_parent_filter_audit.tsv"), sep = "\t")

excluded_isoforms <- isoform_all[
  is_cs(primary_class) & is_pan(cancer_specific_subtype) & cancer_type_count >= 2 &
    !(parent_gene_pair_id %chin% gene_pair_cs_ids &
        parent_breakpoint_id %chin% breakpoint_cs_ids)
]
excluded_isoforms[, `:=`(
  parent_gene_pair_cancer_specific = parent_gene_pair_id %chin% gene_pair_cs_ids,
  parent_breakpoint_cancer_specific = parent_breakpoint_id %chin% breakpoint_cs_ids,
  stage05_exclusion_reason = "Parent gene pair or breakpoint is not Cancer-specific in Stage 03"
)]
fwrite(excluded_isoforms,
       file.path(out, "05_excluded_pan_cancer_isoforms_inconsistent_parent.tsv"), sep = "\t")
pan_atlas <- rbindlist(list(gene_pair_pan, breakpoint_pan, isoform_pan), fill = TRUE, use.names = TRUE)

read_calls <- function(path, pan_ids, level) {
  x <- fread(path, select = intersect(c("sample_id", "feature_id", "sample_support_reads"), names(fread(path, nrows = 0))))
  x <- unique(x[sample_id %chin% cancer_samples$sample_id & feature_id %chin% pan_ids], by = c("sample_id", "feature_id"))
  x <- merge(x, cancer_samples, by = "sample_id", all.x = TRUE)
  x[, feature_level := level]
  x
}
gene_pair_calls <- read_calls(files$gene_pair_calls, gene_pair_pan$feature_id, "Gene pair")
breakpoint_calls <- read_calls(files$breakpoint_calls, breakpoint_pan$feature_id, "Breakpoint")
isoform_calls <- read_calls(files$isoform_calls, isoform_pan$feature_id, "Isoform")
calls <- rbindlist(list(gene_pair_calls, breakpoint_calls, isoform_calls), fill = TRUE)

type_detection <- calls[, .(
  detected_samples = uniqueN(sample_id),
  detected_cell_lines = uniqueN(cell_line),
  supporting_reads = sum(sample_support_reads, na.rm = TRUE)
), by = .(feature_level, feature_id, cancer)]
type_detection <- merge(type_detection, cancer_denominators, by = "cancer", all.x = TRUE)
type_detection[, detection_rate := detected_samples / cancer_type_sample_n]

pan_atlas <- merge(
  pan_atlas,
  type_detection[, .(
    max_cancer_type_detection_rate = max(detection_rate, na.rm = TRUE),
    mean_detected_type_rate = mean(detection_rate, na.rm = TRUE),
    total_supporting_reads = sum(supporting_reads, na.rm = TRUE)
  ), by = .(feature_level, feature_id)],
  by = c("feature_level", "feature_id"), all.x = TRUE
)
pan_atlas[, priority_score :=
  cancer_type_count * 1e9 + cancer_cell_line_count * 1e6 + cancer_sample_count * 1e3 +
  fifelse(is.finite(total_supporting_reads), total_supporting_reads, 0)]
setorder(pan_atlas, feature_level, -priority_score, feature_id)

fwrite(pan_atlas, file.path(out, "05_pan_cancer_feature_atlas.tsv"), sep = "\t")
fwrite(pan_atlas[feature_level == "Gene pair"], file.path(out, "05_pan_cancer_gene_pair_atlas.tsv"), sep = "\t")
fwrite(pan_atlas[feature_level == "Breakpoint"], file.path(out, "05_pan_cancer_breakpoint_atlas.tsv"), sep = "\t")
fwrite(pan_atlas[feature_level == "Isoform"], file.path(out, "05_pan_cancer_isoform_atlas.tsv"), sep = "\t")
fwrite(type_detection, file.path(out, "05_cancer_type_detection_matrix_long.tsv"), sep = "\t")

summary <- pan_atlas[, .(
  feature_count = .N,
  median_cancer_types = median(cancer_type_count),
  max_cancer_types = max(cancer_type_count),
  median_cancer_samples = median(cancer_sample_count),
  median_cell_lines = median(cancer_cell_line_count)
), by = feature_level]
fwrite(summary, file.path(out, "05_pan_cancer_summary.tsv"), sep = "\t")

breadth <- pan_atlas[, .N, by = .(feature_level, cancer_type_count)]
breadth[, proportion := N / sum(N), by = feature_level]
fwrite(breadth, file.path(out, "05_cancer_type_breadth_distribution.tsv"), sep = "\t")

top_features <- pan_atlas[, head(.SD, 30), by = feature_level]
fwrite(top_features, file.path(out, "05_top_pan_cancer_candidates.tsv"), sep = "\t")

# Build explicit, biologically interpretable row labels for the three feature
# levels.  make.unique() is deliberately avoided because labels such as ".1"
# are R display artefacts and can be mistaken for transcript/isoform notation.
# Breakpoint and isoform indices are assigned deterministically within each
# gene pair using the standardized feature_id.
build_heatmap_label_map <- function(level) {
  z <- copy(top_features[
    feature_level == level,
    .(
      feature_id,
      fusion_name,
      base_label = fifelse(
        !is.na(fusion_name) & nzchar(trimws(fusion_name)),
        trimws(fusion_name),
        feature_id
      )
    )
  ])
  setorder(z, base_label, feature_id)
  z[, within_gene_pair_index := seq_len(.N), by = base_label]

  if (level == "Breakpoint") {
    z[, display_label := sprintf("%s [BP%d]", base_label, within_gene_pair_index)]
  } else if (level == "Isoform") {
    z[, display_label := sprintf("%s [ISO%d]", base_label, within_gene_pair_index)]
  } else {
    z[, display_label := base_label]
  }

  z[, feature_level := level]
  setcolorder(z, c(
    "feature_level", "feature_id", "fusion_name", "base_label",
    "within_gene_pair_index", "display_label"
  ))
  z[]
}

heatmap_label_map <- rbindlist(lapply(
  c("Gene pair", "Breakpoint", "Isoform"),
  build_heatmap_label_map
), use.names = TRUE)
fwrite(
  heatmap_label_map,
  file.path(out, "05_top_heatmap_label_map.tsv"),
  sep = "\t"
)

analysis_audit <- data.table(
  item = c("eligible_cancer_samples", "represented_cancer_types", "pan_cancer_definition",
           "hierarchical_parent_requirement", "pan_cancer_gene_pairs",
           "pan_cancer_breakpoints", "pan_cancer_isoforms", "ranking_definition"),
  value = c(nrow(cancer_samples), uniqueN(cancer_samples$cancer),
            "Stage 03 Cancer-specific candidate; detected in >=2 cancer types",
            "Breakpoint requires a Stage 03 Cancer-specific parent gene pair; Isoform requires Stage 03 Cancer-specific parent breakpoint and gene pair",
            nrow(gene_pair_pan), nrow(breakpoint_pan), nrow(isoform_pan),
            "cancer-type breadth, then cell-line breadth, sample recurrence and supporting reads")
)
fwrite(analysis_audit, file.path(out, "05_analysis_audit.tsv"), sep = "\t")

theme_nature <- function(base_size = 10) {
  theme_classic(base_size = base_size, base_family = "Arial") +
    theme(axis.line = element_line(linewidth = 0.45, colour = "black"),
          axis.ticks = element_line(linewidth = 0.4, colour = "black"),
          axis.text = element_text(colour = "black"),
          strip.background = element_blank(), strip.text = element_text(face = "bold"),
          legend.title = element_text(size = 9), legend.text = element_text(size = 8.5),
          plot.margin = margin(7, 9, 7, 7))
}
save_plot <- function(p, stem, w, h) {
  ggsave(file.path(out, paste0(stem, ".png")), p, width = w, height = h, dpi = 600, bg = "white")
  ggsave(file.path(out, paste0(stem, ".pdf")), p, width = w, height = h, device = cairo_pdf, bg = "white")
  ggsave(file.path(out, paste0(stem, ".svg")), p, width = w, height = h, device = svglite, bg = "white")
}

level_colours <- c("Gene pair" = "#3F5B93", "Breakpoint" = "#8A6F88", "Isoform" = "#E64B35")
p_count <- ggplot(summary, aes(feature_level, feature_count, fill = feature_level)) +
  geom_col(width = 0.62) +
  geom_text(aes(label = comma(feature_count)), vjust = -0.35, family = "Arial", size = 3.4) +
  scale_fill_manual(values = level_colours, guide = "none") +
  scale_y_continuous(labels = label_number(big.mark = ","), expand = expansion(mult = c(0, 0.10))) +
  labs(x = NULL, y = "Number of pan-cancer features") + theme_nature()
save_plot(p_count, "05A_pan_cancer_gene_pair_breakpoint_isoform_counts", 5.2, 4.3)

p_breadth <- ggplot(breadth, aes(cancer_type_count, N, colour = feature_level, group = feature_level)) +
  geom_line(linewidth = 0.75) + geom_point(size = 2) +
  scale_colour_manual(values = level_colours, name = NULL) +
  scale_x_continuous(breaks = pretty_breaks()) +
  scale_y_continuous(labels = label_number(big.mark = ",")) +
  labs(x = "Number of cancer types with detection", y = "Number of features") +
  theme_nature() + theme(legend.position = "top")
save_plot(p_breadth, "05B_pan_cancer_breadth_distribution", 5.2, 4.3)

make_heatmap <- function(level) {
  ids <- top_features[feature_level == level, feature_id]
  level_labels <- heatmap_label_map[feature_level == level]
  label_map <- setNames(level_labels$display_label, level_labels$feature_id)
  h <- type_detection[feature_level == level & feature_id %chin% ids]
  grid <- CJ(feature_id = ids, cancer = sort(unique(cancer_samples$cancer)))
  h <- merge(grid, h, by = c("feature_id", "cancer"), all.x = TRUE)
  h[is.na(detection_rate), detection_rate := 0]
  h[, feature_label := factor(label_map[feature_id], levels = rev(unname(label_map[ids])))]
  ggplot(h, aes(cancer, feature_label, fill = detection_rate)) +
    geom_tile(colour = "white", linewidth = 0.2) +
    scale_fill_gradientn(colours = c("#F7F7F7", "#D9EAF4", "#3F5B93", "#E64B35"),
                         values = scales::rescale(c(0, 0.01, 0.15, 1)), limits = c(0, 1),
                         labels = label_percent(accuracy = 1), name = "Detection rate") +
    labs(x = "Cancer type", y = NULL) + theme_nature(8.5) +
    theme(axis.text.x = element_text(angle = 45, hjust = 1), axis.line = element_blank(),
          axis.ticks = element_blank(), legend.position = "right")
}

save_plot(make_heatmap("Gene pair"), "05C_top_pan_cancer_gene_pair_matrix", 8.0, 7.2)
save_plot(make_heatmap("Breakpoint"), "05D_top_pan_cancer_breakpoint_matrix", 8.0, 7.2)
save_plot(make_heatmap("Isoform"), "05E_top_pan_cancer_isoform_matrix", 8.0, 7.2)

message("Pan-cancer statistics completed: ", out)
message("Pan-cancer gene pairs: ", nrow(gene_pair_pan),
        "; breakpoints: ", nrow(breakpoint_pan), "; isoforms: ", nrow(isoform_pan))
