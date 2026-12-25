#ifndef LVS_MANAGER_HPP
#define LVS_MANAGER_HPP

#include <string>

#include "main_config_helpers.hpp"

class LvsManager {
public:
    explicit LvsManager(const MainCliOptions& cli_options);

    bool run_lvs();

private:
    bool run_open_lvs(const std::string& cell_name);

    MainCliOptions cli_options_;
};

#endif // LVS_MANAGER_HPP