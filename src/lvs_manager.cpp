#include "lvs_manager.hpp"

#include "plog/Log.h"

#include "lvs_runner.hpp"
#include "utils.hpp"

LvsManager::LvsManager(const MainCliOptions& cli_options)
    : cli_options_(cli_options) {}

bool LvsManager::run_lvs() {
    std::string sram_cell_name = "sram_x" + std::to_string(cli_options_.num_wls * 2) + "x" + std::to_string(cli_options_.num_data_bits) + "x" + std::to_string(cli_options_.num_banks);
    std::string lvs_log_path;
    std::string lvs_error;

    LOGI << "Running LVS for cell: " << sram_cell_name;
    if (cli_options_.use_openroad || cli_options_.openroad_only) {
        return run_open_lvs(sram_cell_name);
    }
    bool lvs_ok = OpenFinRAM::run_lvs(".", join_path(get_executable_directory(), "results/" + sram_cell_name + "_" + get_run_timestamp() + "/" + sram_cell_name + ".gds"), join_path(get_executable_directory(), "results/" + sram_cell_name + "_" + get_run_timestamp() + "/" + sram_cell_name + ".sp"), sram_cell_name, &lvs_log_path, &lvs_error);

    if (lvs_ok) {
        LOGI << "LVS completed. CORRECT.";
    } else {
        LOGW << "LVS failed or not correct. Log: " << lvs_log_path;
        if (!lvs_error.empty()) {
            LOGW << "LVS error: " << lvs_error;
        }
    }

    return lvs_ok;
}

bool LvsManager::run_open_lvs(const std::string& cell_name) {
    const std::string result = "results/" + cell_name + "_" + get_run_timestamp() + "/" + cell_name;
    const std::string out_dir = "tmp/lvs_" + get_run_timestamp();
    std::string cdl_path = "tech/cdl/asap7sc7p5t_28_R.cdl";
    if (!file_exists(cdl_path)) {
        cdl_path = join_path(get_executable_directory(), cdl_path);
    }
    std::string report;
    const OpenFinRAM::OpenLvsResult lvs = OpenFinRAM::run_open_lvs(
        result + ".gds", result + ".sp", cdl_path, cell_name, out_dir, &report);

    if (lvs == OpenFinRAM::OpenLvsResult::NotRun) {
        LOGW << "No LVS verdict for " << cell_name << ": " << report;
        return false;
    }
    copy_file(join_path(out_dir, "lvs.json"), result + ".lvs.json");
    if (lvs == OpenFinRAM::OpenLvsResult::Match) {
        LOGI << report;
        return true;
    }
    // Reported, not fatal: the views are still written, as with Calibre.
    LOGE << "The layout is not the netlist's circuit (verdict in " << result << ".lvs.json)\n" << report;
    return false;
}
